"""Edge-quality score for a background replacement: how many halo and hole pixels it has.

A metric, not a check: it never changes a verdict. Used by the accuracy report, the quality
gallery and the edge debug script to compare runs.

    halo  an edge pixel of the result that is LIGHTER than both the person nearby and the new
          background (a light glow / fringe). Measured on the real target colour and, because
          a light glow cannot be lighter than pure white, also on a dark PROBE colour that
          makes a light fringe visible (EDGE_Q_PROBE_HEX).
    hole  a pixel inside the hair silhouette (the person outline with small gaps closed) that
          is not fully opaque, so the old background shows through: the "grey patches".
    grey  a pixel the mask keeps as person (alpha > 0.5) whose ORIGINAL colour is the old
          background's, not the person's: a piece of wall that will show as a grey patch.

Pure engine code; all numbers in engine/config.py.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np

from engine import config
from engine.background import _disk, _local_mean_colour, _luma, composite, edge_band, face_hull_mask, parse_hex
from engine.face import Box, FaceData


@dataclass(frozen=True)
class EdgeQuality:
    halo_px: int          # halo pixels on the real target colour
    probe_halo_px: int    # halo pixels on the dark probe colour (light fringes)
    hole_px: int          # see-through pixels inside the hair silhouette
    grey_px: int          # old-background pixels kept as person
    band_px: int          # size of the edge band, for scale
    strand_px: int        # soft (0.05-0.5) pixels outside the 0.5 outline: fine hair kept

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class EdgeMaps:
    """Boolean maps (crop-box size) behind the counts, for debug images."""
    band: np.ndarray
    halo: np.ndarray
    probe_halo: np.ndarray
    hole: np.ndarray
    grey: np.ndarray
    hair_zone: np.ndarray


def zones(face: FaceData, shape: tuple[int, int], offset: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """(hair zone, shoulder zone) masks for an array of `shape` whose top-left is `offset`.

    Hair zone: rows above the chin, outside the face landmark hull (hair, hijab, ears).
    Shoulder zone: rows more than EDGE_Q_SHOULDER_BELOW_CHIN eye-to-chin distances below the chin.
    """
    h, w = shape
    kp = face.key_points
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2 - offset[1]
    chin_y = kp.chin.y - offset[1]
    rows = np.arange(h, dtype=np.float32)[:, None]
    hull = face_hull_mask(face, shape, offset)
    hair = np.broadcast_to(rows < chin_y, shape) & ~hull
    shoulder_y = chin_y + config.EDGE_Q_SHOULDER_BELOW_CHIN * max(chin_y - eye_y, 1.0)
    shoulder = np.broadcast_to(rows > shoulder_y, shape).copy()
    return hair, shoulder


def measure(image: np.ndarray, alpha: np.ndarray, foreground: np.ndarray | None, bg_hex: str,
            face: FaceData, crop_box: Box) -> tuple[EdgeQuality, EdgeMaps]:
    """Score one cut-out. image: original RGB uint8; alpha: full-size float 0-1; foreground:
    estimate_foreground's colours (None = original pixels); crop_box: where the model ran
    (everything outside it is background, so only the box is measured)."""
    ys = slice(int(crop_box.y), int(crop_box.y + crop_box.height))
    xs = slice(int(crop_box.x), int(crop_box.x + crop_box.width))
    img = image[ys, xs]
    a = alpha[ys, xs].astype(np.float32)
    fg = None if foreground is None else foreground[ys, xs]
    rgb01 = img.astype(np.float32) / 255.0
    offset = (int(crop_box.x), int(crop_box.y))
    hair_zone, _ = zones(face, a.shape, offset)

    person = a > config.MASK_THRESHOLD
    band = edge_band(person, config.EDGE_BAND_PX) | ((a > 0) & (a < 1))
    sigma = config.HALO_COLOUR_SIGMA_PX
    # Local person colour: from pixels well inside the person (same rule as refine_edge).
    inner = cv2.erode((a > 0.95).astype(np.uint8), _disk(config.EDGE_BAND_PX)).astype(bool)
    f_col, f_w = _local_mean_colour(rgb01, inner, sigma)
    b_col, b_w = _local_mean_colour(rgb01, a < 0.05, sigma)
    # The BRIGHTEST person pixel nearby, not the average: next to a white collar and dark hair
    # the collar's edge may be as light as the collar (not a halo), only lighter is wrong.
    # Grey dilation = the maximum over a disk; non-person pixels count as 0 (black).
    inner_luma = np.where(inner, _luma(rgb01), 0.0).astype(np.float32)
    person_luma = cv2.dilate(inner_luma, _disk(config.EDGE_Q_PERSON_RADIUS_PX))
    f_seen = person_luma > 0

    def halo_map(hex_colour: str) -> np.ndarray:
        out = composite(img, a, fg, hex_colour).astype(np.float32) / 255.0
        bg_luma = _luma(np.array(parse_hex(hex_colour), np.float32) / 255.0)
        limit = np.maximum(person_luma, bg_luma) + config.EDGE_Q_HALO_TOL
        # Only where the person colour is known (some inner pixels nearby) and the pixel is
        # actually part of the cut-out (alpha > 0): pure background is exactly the new colour.
        return band & (a > 0) & f_seen & (_luma(out) > limit)

    halo = halo_map(bg_hex)
    probe = halo_map(config.EDGE_Q_PROBE_HEX)

    # Hair silhouette = the 0.5 outline with gaps up to EDGE_Q_CLOSE_PX closed; its inside
    # (more than EDGE_BAND_PX from the outline) should be opaque.
    closed = cv2.morphologyEx(person.astype(np.uint8), cv2.MORPH_CLOSE, _disk(config.EDGE_Q_CLOSE_PX))
    inside = cv2.erode(closed, _disk(config.EDGE_BAND_PX)).astype(bool)
    hole = inside & hair_zone & (a < config.EDGE_Q_OPAQUE)

    # Old background kept as person: original colour close to the local background and
    # clearly different from the local person colour (both must have been seen nearby).
    d_bg = np.linalg.norm(rgb01 - b_col, axis=2)
    d_fg = np.linalg.norm(rgb01 - f_col, axis=2)
    grey = (person & hair_zone & (b_w > 0.01) & (f_w > 0.01)
            & (d_bg < config.EDGE_Q_GREY_BG_DIST) & (d_fg > config.EDGE_Q_GREY_FG_DIST))

    outline = cv2.dilate(person.astype(np.uint8), _disk(config.EDGE_BAND_PX)).astype(bool)
    strands = outline & ~person & (a > 0.05)
    q = EdgeQuality(int(halo.sum()), int(probe.sum()), int(hole.sum()), int(grey.sum()),
                    int(band.sum()), int(strands.sum()))
    return q, EdgeMaps(band, halo, probe, hole, grey, hair_zone)
