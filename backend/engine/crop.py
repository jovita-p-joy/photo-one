"""Where to cut the output photo out of the source photo.

compute_crop works out a CropPlan for one output of one document:
- head height in px = chin_y - top_y, where top_y is the hair top (head.top "hair") or the
  crown estimate ("crown");
- scale so that the head is the MIDDLE of the document's head.height_pct range of the
  output height;
- horizontal centre = midpoint between the eyes;
- vertical: the head top sits HEAD_TOP_MARGIN_SHARE of the leftover space (crop height
  minus head height) below the top edge.
If the box reaches outside the photo: edits allowed -> padded with the background colour;
edits not allowed -> CropFailure (we must not invent pixels the camera did not take).
Straightening (rotating so the eyes are level) is also an edit, so only with edits allowed.

apply_crop then cuts that box out (rotating first if planned), at SOURCE resolution;
export.py resizes it to the exact output size.

Pure engine code: no web imports. All numbers come from engine/config.py.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np

from engine import config
from engine.checks import Check
from engine.face import FaceMeasurement
from engine.head import HeadTop, face_axes
from engine.rules import Document, Output

# What the customer should do when the crop does not fit, per side of the photo.
MOVE_BACK_MESSAGES = {
    "top": "Move back so there is space above your head.",
    "bottom": "Move back so your shoulders are in the photo.",
    "left": "Move back, or move to the centre, so there is space on both sides of your head.",
    "right": "Move back, or move to the centre, so there is space on both sides of your head.",
}


@dataclass(frozen=True)
class CropPlan:
    output_id: str
    out_size: tuple[int, int]        # (width, height) of the final output, px
    angle_deg: float                 # rotation before cutting (cv2 sense: + = counter-clockwise); 0 = none
    center: tuple[float, float]      # rotation centre = eye midpoint (source px)
    box: tuple[int, int, int, int]   # x0, y0, x1, y1 in the (straightened) source; may reach outside
    scale: float                     # output px per source px
    top_y: float                     # head top used, in the (straightened) source
    chin_y: float
    eye_x: float
    head_px: float                   # chin_y - top_y
    target_pct: float                # head height the plan aims for, % of output height
    top_source: str                  # "hair_top" or "crown_estimate"
    pad: dict[str, int]              # px of the box outside the photo, per side (0 = none)

    @property
    def padded(self) -> bool:
        return any(self.pad.values())

    def to_dict(self) -> dict:
        d = asdict(self)
        d["padded"] = self.padded
        return d


@dataclass(frozen=True)
class CropFailure:
    output_id: str
    checks: list[Check]              # one failed check per side that does not fit
    # The output px per source px the crop WOULD have used: the resolution check still runs
    # on a refused crop, so the customer hears every reason at once (part 6b).
    scale: float | None = None

    def to_dict(self) -> dict:
        return {"output_id": self.output_id, "checks": [c.to_dict() for c in self.checks], "scale": self.scale}


def _head_in_frame(face: FaceMeasurement, head: HeadTop, document: Document, straighten: bool):
    """(top_y, chin_y, eye_x, eye_y, top_source) in the frame the crop is cut from.

    Not straightened: image rows, as measured (top = hair_top_y or crown_y, chin landmark).
    Straightened: the photo is rotated about the eye midpoint until the eyes are level, so
    the eye midpoint stays put and the face's own up axis becomes vertical. Distances
    measured ALONG that axis (eye-to-chin d, hair height above the eyes) become plain row
    differences: chin = eye_y + d, top = eye_y - above.
    """
    f = face.face
    eyes, _, d = face_axes(f)
    want_hair = document.head.top == "hair"
    if straighten:
        if want_hair and head.hair_height_axis is not None:
            above, src = head.hair_height_axis, "hair_top"
        else:  # crown rule, or no hair top found: proportion-based crown
            above, src = config.CROWN_K * d, "crown_estimate"
        return eyes[1] - above, eyes[1] + d, float(eyes[0]), float(eyes[1]), src
    if want_hair:
        # head_top_y is hair_top_y, or the crown estimate if no hair top was found.
        top, src = head.head_top_y, head.source
    else:
        top, src = head.crown_y, "crown_estimate"
    return float(top), float(f.key_points.chin.y), float(eyes[0]), float(eyes[1]), src


def _fit_axis(start: float, length: float, limit: int) -> float:
    """Shift a [start, start+length) span inward if it overhangs [0, limit) by no more than
    CROP_EDGE_TOLERANCE_PX (rounding), so that a fraction of a pixel is never a reason to
    pad or refuse. Returns the (possibly shifted) start."""
    tol = config.CROP_EDGE_TOLERANCE_PX
    if -tol <= start < 0:
        start = 0.0
    end = start + length
    if limit < end <= limit + tol:
        start -= end - limit
    return start


def compute_crop(face: FaceMeasurement, head: HeadTop, document: Document, output: Output) -> CropPlan | CropFailure:
    """Plan the crop of `output` (an output with crop: true) from the measured photo."""
    if not output.crop:
        raise ValueError(f"output '{output.id}' has crop: false; it is not cropped (see export.render_uncropped)")
    if face.face is None:
        raise ValueError("compute_crop needs a detected face")

    roll = face.face.pose.roll
    straighten = document.edits_allowed and abs(roll) >= config.STRAIGHTEN_MIN_DEG
    top_y, chin_y, eye_x, eye_y, top_source = _head_in_frame(face, head, document, straighten)
    head_px = chin_y - top_y
    if head_px <= 0:
        raise ValueError(f"head top ({top_y:.1f}) is not above the chin ({chin_y:.1f})")

    out_w, out_h = output.pixel_size()
    pct_min, pct_max = document.head.height_pct
    target_pct = document.head.target_pct or (pct_min + pct_max) / 2
    # Scale: the head must become target_pct of the output height.
    scale = (target_pct / 100) * out_h / head_px
    crop_w, crop_h = out_w / scale, out_h / scale  # the box size in source pixels

    img_w, img_h = face.image_width, face.image_height
    roll_angle = -roll if straighten else 0.0
    y0 = top_y - config.HEAD_TOP_MARGIN_SHARE * (crop_h - head_px)
    # Never cut the hair top: at least CROP_MIN_HEADROOM_PCT of the height above it.
    y0 = min(y0, top_y - config.CROP_MIN_HEADROOM_PCT / 100 * crop_h)
    x0 = eye_x - crop_w / 2
    x0 = _fit_axis(x0, crop_w, img_w)
    y0 = _fit_axis(y0, crop_h, img_h)
    bx0, by0 = int(round(x0)), int(round(y0))
    bx1, by1 = bx0 + int(round(crop_w)), by0 + int(round(crop_h))

    pad = {
        "top": max(0, -by0),
        "bottom": max(0, by1 - img_h),
        "left": max(0, -bx0),
        "right": max(0, bx1 - img_w),
    }
    if not document.edits_allowed and any(pad.values()):
        # Not allowed to add pixels: tell the customer which side lacks space.
        checks = [
            Check(
                id=f"crop_space_{side}",
                level="fail",
                value=px,
                threshold=0,
                message=MOVE_BACK_MESSAGES[side],
            )
            for side, px in pad.items()
            if px > 0
        ]
        return CropFailure(output.id, checks, scale=float(scale))

    # cv2 angles are counter-clockwise-positive on screen, and roll > 0 means the face is
    # turned counter-clockwise, so rotating by -roll levels the eyes.
    angle = roll_angle
    return CropPlan(
        output_id=output.id,
        out_size=(out_w, out_h),
        angle_deg=float(angle),
        center=(eye_x, eye_y),
        box=(bx0, by0, bx1, by1),
        scale=float(scale),
        top_y=float(top_y),
        chin_y=float(chin_y),
        eye_x=eye_x,
        head_px=float(head_px),
        target_pct=float(target_pct),
        top_source=top_source,
        pad=pad,
    )


def apply_crop(image: np.ndarray, plan: CropPlan, pad_value=0, interpolation: int = cv2.INTER_CUBIC) -> np.ndarray:
    """Cut plan.box out of `image` (RGB uint8, or a float alpha mask), at source resolution.

    Not rotated: plain slicing; anything outside the photo is pad_value. The pixels are the
    photo's own, untouched (no resampling at this step).
    Rotated: one warpAffine maps the box straight out of the original photo (rotation about
    the eye midpoint + shift to the box corner), so no pixels are lost at the canvas edge.
    pad_value fills what falls outside the photo. Use INTER_LINEAR for masks (cubic can
    overshoot 0..1).
    """
    x0, y0, x1, y1 = plan.box
    w, h = x1 - x0, y1 - y0
    if plan.angle_deg:
        m = cv2.getRotationMatrix2D(plan.center, plan.angle_deg, 1.0)
        m[0, 2] -= x0  # then shift so that the box's top-left corner becomes (0, 0)
        m[1, 2] -= y0
        border = pad_value if np.isscalar(pad_value) else tuple(float(v) for v in pad_value)
        return cv2.warpAffine(image, m, (w, h), flags=interpolation,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=border)

    ih, iw = image.shape[:2]
    out = np.empty((h, w) + image.shape[2:], image.dtype)
    out[...] = pad_value
    # The part of the box that lies inside the photo, in photo and in output coordinates.
    sx0, sy0, sx1, sy1 = max(x0, 0), max(y0, 0), min(x1, iw), min(y1, ih)
    if sx1 > sx0 and sy1 > sy0:
        out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = image[sy0:sy1, sx0:sx1]
    return out


def studio_crop(face: FaceMeasurement, head: HeadTop, output: Output) -> CropPlan:
    """Demo studio mode: the photo's OWN framing, never zoomed in (no head-size rule).

    The box has the output's shape (3:4) and is as tall as the photo, centred left-right on
    the face (white is padded in where it reaches past a side; the person is already on
    white). A photo narrower than that keeps its full width and is cut in height instead,
    with STUDIO_TOP_MARGIN_PCT of the box above the hair (or from the photo's top).
    No rotation: the photo stays as taken."""
    if face.face is None:
        raise ValueError("studio_crop needs a detected face")
    out_w, out_h = output.pixel_size()
    aspect = out_w / out_h
    img_w, img_h = face.image_width, face.image_height
    eyes, _, _ = face_axes(face.face)
    eye_x, eye_y = float(eyes[0]), float(eyes[1])
    top_y, chin_y = float(head.head_top_y), float(face.face.key_points.chin.y)

    crop_h = float(img_h)
    crop_w = crop_h * aspect
    if crop_w > img_w:                       # narrower photo: full width, cut the height
        crop_w = float(img_w)
        crop_h = crop_w / aspect
    x0 = eye_x - crop_w / 2                  # face centred left-right
    y0 = 0.0
    if crop_h < img_h:
        y0 = min(max(top_y - config.STUDIO_TOP_MARGIN_PCT / 100 * crop_h, 0.0), img_h - crop_h)
    bx0, by0 = int(round(x0)), int(round(y0))
    bx1, by1 = bx0 + int(round(crop_w)), by0 + int(round(crop_h))
    pad = {"top": max(0, -by0), "bottom": max(0, by1 - img_h),
           "left": max(0, -bx0), "right": max(0, bx1 - img_w)}
    head_px = chin_y - top_y
    return CropPlan(
        output_id=output.id, out_size=(out_w, out_h), angle_deg=0.0, center=(eye_x, eye_y),
        box=(bx0, by0, bx1, by1), scale=out_h / (by1 - by0), top_y=top_y, chin_y=chin_y,
        eye_x=eye_x, head_px=head_px, target_pct=head_px / (by1 - by0) * 100,
        top_source=head.source, pad=pad)
