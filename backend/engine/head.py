"""Top of the head ("head_top"), needed for the head-height rule in cropping.

MediaPipe's highest landmark (forehead_top) is near the hairline, not the top of the head,
so we use two independent estimates:
- hair_top:       from the background-removal mask (the top of the hair / head covering).
- crown_estimate: from face proportions (works even if the mask is wrong).
When they agree we can trust the result; when they disagree a lot, confidence drops.

Pure engine code: no web imports. All numbers come from engine/config.py.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from engine import config
from engine.face import FaceData


@dataclass(frozen=True)
class HeadTop:
    hair_top_y: int | None   # first mask row with enough foreground; None = not found
    crown_y: float           # proportion-based estimate (may be < 0: above the image)
    head_top_y: float        # the value to use: hair_top_y if found, else crown_y
    source: str              # "hair_top" or "crown_estimate"
    confidence: float        # 0-1: how well the two estimates agree
    cut_off: bool            # hair reaches image row 0: the real top may be higher

    def to_dict(self) -> dict:
        return asdict(self)


def _eye_y(face: FaceData) -> float:
    kp = face.key_points
    return (kp.left_eye.y + kp.right_eye.y) / 2


def hair_top(alpha: np.ndarray, face: FaceData) -> int | None:
    """First row from the top where >= HAIR_ROW_MIN_FRAC of a column band is foreground.

    The band is the face centre +/- HAIR_BAND_HALF_WIDTH face widths, so a raised hand or
    a shoulder at the sides does not count as "hair". Requiring a share of the band (not a
    single pixel) ignores a few stray hairs. Only rows above the eyes are searched.
    """
    b = face.box
    cx = b.x + b.width / 2
    half = config.HAIR_BAND_HALF_WIDTH * b.width
    h, w = alpha.shape
    x0, x1 = max(0, int(round(cx - half))), min(w, int(round(cx + half)) + 1)
    y_end = min(h, int(_eye_y(face)))
    if x1 <= x0 or y_end <= 0:
        return None
    band = alpha[:y_end, x0:x1] > config.MASK_THRESHOLD
    row_frac = band.mean(axis=1)                       # share of foreground in each row
    rows = np.flatnonzero(row_frac >= config.HAIR_ROW_MIN_FRAC)
    return int(rows[0]) if rows.size else None


def crown_estimate(face: FaceData) -> float:
    """eye_y - CROWN_K * (chin_y - eye_y): with K=1 the eyes sit halfway down the head."""
    eye_y = _eye_y(face)
    return eye_y - config.CROWN_K * (face.key_points.chin.y - eye_y)


def measure_head_top(alpha: np.ndarray, face: FaceData) -> HeadTop:
    hair = hair_top(alpha, face)
    crown = crown_estimate(face)
    eye_to_chin = max(face.key_points.chin.y - _eye_y(face), 1e-6)
    if hair is None:
        return HeadTop(None, crown, crown, "crown_estimate", 0.0, False)
    # Disagreement measured in eye-to-chin distances, so it does not depend on photo size.
    disagree = abs(hair - crown) / eye_to_chin
    confidence = float(np.clip(1.0 - disagree / config.HEAD_DISAGREE_SCALE, 0.0, 1.0))
    cut_off = hair == 0
    if cut_off:
        confidence /= 2  # the true top is somewhere above the image
    return HeadTop(hair, crown, float(hair), "hair_top", confidence, cut_off)
