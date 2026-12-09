"""Edge-quality score for a background replacement: how many halo and hole pixels it has.

A metric, not a check: it never changes a verdict. Used by the accuracy report, the quality
gallery and the edge debug script to compare runs.

    halo  an edge pixel of the result that is LIGHTER than both the person nearby and the new
          background (a light glow / fringe). Measured on the real target colour and, because
          a light glow cannot be lighter than pure white, also on a dark PROBE colour that
          makes a light fringe visible (EDGE_Q_PROBE_HEX).
    hole  a pixel inside the hair silhouette (the person outline with small gaps closed), above
          the eye line, that is not fully opaque, so the old background shows through: the
          "grey patches" at the hair top.
    grey  a pixel the RESULT shows with the old background's colour inside the hair (alpha >
          0.5, colour close to the nearby old wall, far from the nearby hair): a grey patch.

Pure engine code; all numbers in engine/config.py.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np

from engine import config
# Only helpers that also existed before the part-15 edge fixes: the scorer must not share
# code with what it scores, and the gallery runs it on the OLD pipeline too (a git worktree
# of the commit before the fixes), so both are measured the same way.
from engine.background import _disk, _local_mean_colour, _luma, composite, edge_band, face_hull_mask, parse_hex
from engine.face import Box, FaceData


def _hair_zone(face: FaceData, shape: tuple[int, int], offset: tuple[int, int]) -> np.ndarray:
    """Rows above the chin, outside the face landmark hull."""
    rows = np.arange(shape[0], dtype=np.float32)[:, None]
    above = np.broadcast_to(rows < face.key_points.chin.y - offset[1], shape)
    return above & ~face_hull_mask(face, shape, offset)


def _person_luma(rgb01: np.ndarray, a: np.ndarray) -> np.ndarray:
    """Brightness of the brightest solid person pixel within EDGE_Q_PERSON_RADIUS_PX (0 if none)."""
    inner = cv2.erode((a > 0.95).astype(np.uint8), _disk(config.EDGE_BAND_PX)).astype(bool)
    luma = np.where(inner, _luma(rgb01), 0.0).astype(np.float32)
    return cv2.dilate(luma, _disk(config.EDGE_Q_PERSON_RADIUS_PX))


@dataclass(frozen=True)
class EdgeQuality:
    halo_px: int          # halo pixels on the real target colour
    probe_halo_px: int    # halo pixels on the dark probe colour (light fringes)
    hole_px: int          # see-through pixels inside the hair silhouette
    grey_px: int          # old-background colour shown as hair
    band_px: int          # size of the edge band, for scale
    strand_px: int        # soft (0.05-0.5) pixels just outside the 0.5 outline: fine hair kept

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
    hair = _hair_zone(face, a.shape, (int(crop_box.x), int(crop_box.y)))

    person = a > config.MASK_THRESHOLD
    band = edge_band(person, config.EDGE_BAND_PX) | ((a > 0) & (a < 1))
    person_luma = _person_luma(rgb01, a)   # brightest solid person pixel nearby

    def halo_map(hex_colour: str) -> np.ndarray:
        out = composite(img, a, fg, hex_colour).astype(np.float32) / 255.0
        bg_luma = _luma(np.array(parse_hex(hex_colour), np.float32) / 255.0)
        limit = np.maximum(person_luma, bg_luma) + config.EDGE_Q_HALO_TOL
        # Only where a person pixel was seen nearby and the pixel is part of the cut-out
        # (alpha > 0): pure background is exactly the new colour.
        return band & (a > 0) & (person_luma > 0) & (_luma(out) > limit)

    halo = halo_map(bg_hex)
    probe = halo_map(config.EDGE_Q_PROBE_HEX)

    # Hair silhouette = the 0.5 outline with gaps up to EDGE_Q_CLOSE_PX closed; its inside
    # (more than EDGE_BAND_PX from the outline) should be opaque.
    closed = cv2.morphologyEx(person.astype(np.uint8), cv2.MORPH_CLOSE, _disk(config.EDGE_Q_CLOSE_PX))
    inside = cv2.erode(closed, _disk(config.EDGE_BAND_PX)).astype(bool)
    # Holes are counted only ABOVE the eye line (the hair top): lower down, the closed
    # silhouette also bridges real gaps (between a loose strand and the cheek, or hair and the
    # neck), which are background, not holes.
    kp = face.key_points
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2 - int(crop_box.y)
    above_eyes = np.arange(a.shape[0])[:, None] < eye_y
    hole = inside & hair & above_eyes & (a < config.EDGE_Q_OPAQUE)

    # Grey: what the RESULT shows (the foreground colour), compared with the old local
    # background and local hair colours from the original photo.
    shown = rgb01 if fg is None else fg
    sigma = config.HALO_COLOUR_SIGMA_PX
    inner = cv2.erode((a > 0.95).astype(np.uint8), _disk(config.EDGE_BAND_PX)).astype(bool)
    f_col, f_w = _local_mean_colour(rgb01, inner, sigma)
    b_col, b_w = _local_mean_colour(rgb01, a < 0.05, sigma)
    grey = (person & hair & (b_w > 0.01) & (f_w > 0.01)
            & (np.linalg.norm(shown - b_col, axis=2) < config.EDGE_Q_GREY_BG_DIST)
            & (np.linalg.norm(shown - f_col, axis=2) > config.EDGE_Q_GREY_FG_DIST))

    outline = cv2.dilate(person.astype(np.uint8), _disk(config.EDGE_BAND_PX)).astype(bool)
    strands = outline & ~person & (a > 0.05)
    q = EdgeQuality(int(halo.sum()), int(probe.sum()), int(hole.sum()), int(grey.sum()),
                    int(band.sum()), int(strands.sum()))
    return q, EdgeMaps(band, halo, probe, hole, grey)
