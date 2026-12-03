"""Top of the head ("head_top"), needed for the head-height rule in cropping.

MediaPipe's highest landmark (forehead_top) is near the hairline, not the top of the head,
so we use two independent estimates:
- hair_top:       from the background-removal mask (the top of the hair / head covering).
- crown_estimate: from face proportions (works even if the mask is wrong), measured along
                  the face's own up direction so a tilted head is handled.
When they agree we can trust the result; when they disagree a lot, confidence drops.

Pure engine code: no web imports. All numbers come from engine/config.py.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np

from engine import config
from engine.face import FaceData


@dataclass(frozen=True)
class HeadTop:
    hair_top_y: int | None   # first mask row with enough foreground; None = not found
    crown_x: float           # proportion-based estimate, measured along the face's own axis
    crown_y: float           # (so it follows a tilted head); y may be < 0: above the image
    head_top_y: float        # the value to use: hair_top_y if found, else crown_y
    source: str              # "hair_top" or "crown_estimate"
    confidence: float        # 0-1: how well the two estimates agree
    cut_off: bool            # hair reaches image row 0: the real top may be higher
    # Hair top's height above the eye midpoint, along the face's own up axis (px); None if
    # not found. Cropping uses it when the photo is straightened (rotated about the eyes).
    hair_height_axis: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _eye_y(face: FaceData) -> float:
    kp = face.key_points
    return (kp.left_eye.y + kp.right_eye.y) / 2


def face_axes(face: FaceData) -> tuple[np.ndarray, np.ndarray, float]:
    """The face's own frame: (eye midpoint, unit "up" vector, eye-to-chin distance), in
    image pixels.

    "Up" is perpendicular to the line between the irises, the same line the roll angle
    (pose.roll = roll_eyes) is measured from, so this is "straight up, rotated by the roll".
    Using the vector directly avoids converting to degrees and back. For an upright face
    up = (0, -1) (image y points down). eye_to_chin is measured ALONG this axis, so a tilted
    head gives the same distance as an upright one.
    """
    kp = face.key_points
    right = np.array([kp.right_eye.x, kp.right_eye.y], float)   # image left
    left = np.array([kp.left_eye.x, kp.left_eye.y], float)      # image right
    eyes = (left + right) / 2
    across = left - right                                       # points image-right
    across /= max(np.linalg.norm(across), 1e-9)
    up = np.array([across[1], -across[0]])                      # rotate 90 deg: (1,0) -> (0,-1)
    chin = np.array([kp.chin.x, kp.chin.y], float)
    eye_to_chin = float(np.dot(eyes - chin, up))
    return eyes, up, max(eye_to_chin, 1e-6)


def crown_point(face: FaceData) -> tuple[float, float]:
    """Proportion-based top of the head, (x, y) in image pixels: from the eye midpoint go
    CROWN_K eye-to-chin distances along the face's own up direction."""
    eyes, up, eye_to_chin = face_axes(face)
    p = eyes + config.CROWN_K * eye_to_chin * up
    return float(p[0]), float(p[1])


def hair_top(alpha: np.ndarray, face: FaceData) -> int | None:
    """First row from the top where >= HAIR_ROW_MIN_FRAC of a column band is foreground.

    The band is the face centre +/- HAIR_BAND_HALF_WIDTH face widths, so a raised hand or
    a shoulder at the sides does not count as "hair". Requiring a share of the band (not a
    single pixel) ignores a few stray hairs. Only rows above the eyes are searched.
    """
    b = face.box
    return _first_full_row(alpha, b.x + b.width / 2, config.HAIR_BAND_HALF_WIDTH * b.width, _eye_y(face))


def _first_full_row(alpha: np.ndarray, cx: float, half: float, y_end: float) -> int | None:
    """First row above y_end where >= HAIR_ROW_MIN_FRAC of the columns cx +/- half are
    foreground (the rule described in hair_top)."""
    h, w = alpha.shape
    x0, x1 = max(0, int(round(cx - half))), min(w, int(round(cx + half)) + 1)
    y_end = min(h, int(y_end))
    if x1 <= x0 or y_end <= 0:
        return None
    band = alpha[:y_end, x0:x1] > config.MASK_THRESHOLD
    row_frac = band.mean(axis=1)                       # share of foreground in each row
    rows = np.flatnonzero(row_frac >= config.HAIR_ROW_MIN_FRAC)
    return int(rows[0]) if rows.size else None


def hair_height_along_axis(alpha: np.ndarray, face: FaceData) -> float | None:
    """Distance from the eye midpoint up to the hair top, measured along the face's own up
    direction (px). None if no hair top is found.

    The mask is rotated so the face is upright (eyes level), and hair_top's row rule is
    applied there. This is what the crown estimate is compared with: for a tilted head the
    image-topmost point of the hair is higher than the top along the face axis, so comparing
    in image rows would lower the confidence just because of the tilt.
    """
    eyes, up, eye_to_chin = face_axes(face)
    kp = face.key_points
    face_w = float(np.hypot(kp.left_face_edge.x - kp.right_face_edge.x, kp.left_face_edge.y - kp.right_face_edge.y))
    # Tilt angle: 0 when up = (0, -1); positive when the head leans to the image left
    # (counter-clockwise on screen). Rotating the mask by -tilt makes the face upright.
    tilt = float(np.degrees(np.arctan2(-up[0], -up[1])))
    # Rotate only a window around the head into a new image whose (R, R) is the eye
    # midpoint; R = 3 eye-to-chin distances is far more than any head (K is about 1).
    r = int(np.ceil(3 * eye_to_chin))
    m = cv2.getRotationMatrix2D((float(eyes[0]), float(eyes[1])), -tilt, 1.0)
    m[0, 2] += r - eyes[0]
    m[1, 2] += r - eyes[1]
    upright = cv2.warpAffine(alpha.astype(np.float32), m, (2 * r + 1, r + 1), flags=cv2.INTER_LINEAR, borderValue=0)
    row = _first_full_row(upright, r, config.HAIR_BAND_HALF_WIDTH * face_w, r)
    return None if row is None else float(r - row)


def crown_estimate(face: FaceData) -> float:
    """Image y of crown_point. For an upright face: eye_y - CROWN_K * (chin_y - eye_y), i.e.
    with K=1 the eyes sit halfway down the head."""
    return crown_point(face)[1]


def measure_head_top(alpha: np.ndarray, face: FaceData) -> HeadTop:
    hair = hair_top(alpha, face)          # image row: what later steps crop to
    crown_x, crown = crown_point(face)
    _, _, eye_to_chin = face_axes(face)   # along the face axis: not shortened by a tilt
    hair_h = hair_height_along_axis(alpha, face)
    if hair is None:
        return HeadTop(None, crown_x, crown, crown, "crown_estimate", 0.0, False)
    if hair_h is None:  # found in image rows but not once upright: cannot compare, trust 0
        return HeadTop(hair, crown_x, crown, float(hair), "hair_top", 0.0, hair == 0)
    # Both estimates compared in the face's own frame (height above the eyes along the up
    # axis), in eye-to-chin distances, so neither tilt nor photo size changes the result.
    disagree = abs(hair_h - config.CROWN_K * eye_to_chin) / eye_to_chin
    confidence = float(np.clip(1.0 - disagree / config.HEAD_DISAGREE_SCALE, 0.0, 1.0))
    cut_off = hair == 0
    if cut_off:
        confidence /= 2  # the true top is somewhere above the image
    return HeadTop(hair, crown_x, crown, float(hair), "hair_top", confidence, cut_off, hair_h)
