"""Demo studio mode: studio portrait framing and a natural studio retouch.

A DEMO look for showing the app, NOT for official documents: the head is framed at 55-60 %
of the photo height (outside most documents' ranges) and the face is retouched (passport
offices do not accept retouched photos). The API uses it only when DEMO_STUDIO is set.

- studio_document(doc): the same document (same outputs, same pixel sizes) with studio
  framing rules: head % from STUDIO_HEAD_PCT, a fixed space above the hair, white background,
  edits allowed. The normal crop + verify then frame and check against these numbers.
- retouch(fg, alpha, face, offset, strength): the retouch on the person's colours, at source
  resolution, before compositing (called from finish.finish_source).
All numbers: STUDIO_* in engine/config.py.
"""
from __future__ import annotations

import cv2
import numpy as np

from engine import config
from engine.face import FaceData
from engine.rules import Document

# MediaPipe face-mesh landmark numbers (of 478). "Right" = the subject's right (image left).
FACE_OVAL = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400,
             377, 152, 148, 176, 149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]
EYE_RIGHT = [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246]
EYE_LEFT = [263, 249, 390, 373, 374, 380, 381, 382, 362, 398, 384, 385, 386, 387, 388, 466]
LOWER_LID_RIGHT = [33, 7, 163, 144, 145, 153, 154, 155, 133]
LOWER_LID_LEFT = [263, 249, 390, 373, 374, 380, 381, 382, 362]
BROW_RIGHT = [46, 53, 52, 65, 55, 70, 63, 105, 66, 107]
BROW_LEFT = [276, 283, 282, 295, 285, 300, 293, 334, 296, 336]
LIPS = [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185]
IRIS_RIGHT = (468, [469, 470, 471, 472])   # centre, 4 points on the iris edge
IRIS_LEFT = (473, [474, 475, 476, 477])


def studio_document(doc: Document) -> Document:
    """`doc` with studio framing: same slug, outputs and quality settings; head % and the
    space above the hair from config; white background (replaced), edits allowed."""
    data = doc.model_dump()
    data["edits_allowed"] = True
    data["background"] = {"target": config.STUDIO_BACKGROUND, "accepted": ["white"],
                          "require_contrast_with_subject": False}
    lo, hi = config.STUDIO_HEAD_PCT
    # Aim at the middle of 55-60 %; accept up to STUDIO_HEAD_PCT_MAX (a larger head instead of
    # white below a photo that ends just under the chest, see crop.compute_crop).
    data["head"] = {"top": "hair", "height_pct": (lo, config.STUDIO_HEAD_PCT_MAX), "height_mm": None,
                    "allow_hair_crop": False, "eye_line_pct": None,
                    "top_margin_pct": config.STUDIO_TOP_MARGIN_PCT, "target_pct": (lo + hi) / 2}
    return Document.model_validate(data)


def strength_params(strength: str) -> dict[str, float]:
    try:
        return config.STUDIO_RETOUCH_STRENGTHS[strength]
    except KeyError:
        raise ValueError(f"unknown studio strength {strength!r}; "
                         f"one of {sorted(config.STUDIO_RETOUCH_STRENGTHS)}") from None


# ------------------------------------------------------------------ masks


def _pts(face: FaceData, idx: list[int], offset: tuple[int, int]) -> np.ndarray:
    return np.array([(face.landmarks[i][0] - offset[0], face.landmarks[i][1] - offset[1]) for i in idx],
                    np.float32)


def _poly(shape: tuple[int, int], pts: np.ndarray) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.round(pts).astype(np.int32)], 1)
    return m


def _feather(m: np.ndarray, sigma: float) -> np.ndarray:
    m = m.astype(np.float32)
    return cv2.GaussianBlur(m, (0, 0), sigma) if sigma >= 0.3 else m


def _dilate(m: np.ndarray, r: int) -> np.ndarray:
    if r < 1:
        return m
    return cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))


def feature_mask(face: FaceData, shape: tuple[int, int], offset: tuple[int, int], pad: int) -> np.ndarray:
    """Eyes, eyebrows and lips (uint8 0/1), grown by `pad` px: never smoothed."""
    m = np.zeros(shape, np.uint8)
    for idx in (EYE_RIGHT, EYE_LEFT, BROW_RIGHT, BROW_LEFT, LIPS):
        m |= _poly(shape, _pts(face, idx, offset))
    return _dilate(m, pad)


def skin_mask(lab: np.ndarray, alpha: np.ndarray, face: FaceData, offset: tuple[int, int],
              features: np.ndarray) -> np.ndarray:
    """Skin weight 0-1: colour close to the face's own skin (Mahalanobis distance in Lab from
    the face oval minus features), on the person, near the face. Hair, clothes and lips of
    another colour fall outside; the features are cut out."""
    h, w = alpha.shape
    fw = float(face.box.width)
    oval = _poly((h, w), _pts(face, FACE_OVAL, offset))
    core = cv2.erode(oval, np.ones((3, 3), np.uint8), iterations=max(1, int(0.04 * fw))).astype(bool)
    sample = core & ~features.astype(bool) & (alpha > 0.9)
    if sample.sum() < 50:
        return np.zeros((h, w), np.float32)
    px = lab[sample].reshape(-1, 3)
    mean = px.mean(axis=0)
    cov = np.cov(px.T) + np.eye(3, dtype=np.float64) * 1.0     # +1: never singular
    inv = np.linalg.inv(cov).astype(np.float32)
    d = lab.reshape(-1, 3) - mean.astype(np.float32)
    dist = np.sqrt(np.maximum(np.einsum("ij,jk,ik->i", d, inv, d), 0)).reshape(h, w)
    lo, hi = config.STUDIO_SKIN_DIST_FULL, config.STUDIO_SKIN_DIST_MAX
    skin = np.clip((hi - dist) / (hi - lo), 0.0, 1.0)
    # Only near the face: a box around it (reach in face widths), and on the person.
    reach = config.STUDIO_SKIN_REACH_FACE * fw
    bx0, by0 = face.box.x - offset[0] - reach, face.box.y - offset[1] - 0.5 * reach
    bx1, by1 = face.box.x + face.box.width - offset[0] + reach, face.box.y + face.box.height - offset[1] + reach
    near = np.zeros((h, w), np.float32)
    near[max(0, int(by0)):max(0, int(by1)), max(0, int(bx0)):max(0, int(bx1))] = 1.0
    skin *= near * np.clip(alpha, 0.0, 1.0)
    skin *= 1.0 - _feather(features, max(1.0, 0.006 * fw))
    return _feather(skin, max(1.0, 0.006 * fw))


def sclera_mask(lab: np.ndarray, face: FaceData, shape: tuple[int, int], offset: tuple[int, int]) -> np.ndarray:
    """The eye whites (0-1): inside the eye outline, outside the iris disc, light pixels."""
    m = np.zeros(shape, np.uint8)
    for eye, (centre, ring) in ((EYE_RIGHT, IRIS_RIGHT), (EYE_LEFT, IRIS_LEFT)):
        e = _poly(shape, _pts(face, eye, offset))
        c = _pts(face, [centre], offset)[0]
        r = float(np.linalg.norm(_pts(face, ring, offset) - c, axis=1).mean()) * 1.1
        cv2.circle(e, (int(round(c[0])), int(round(c[1]))), int(round(r)), 0, -1)
        m |= e
    light = lab[..., 0] > 45.0               # the iris and lashes are darker than the white
    return _feather(m.astype(bool) & light, 0.6)


# ------------------------------------------------------------------ retouch


def _guided_self(p: np.ndarray, r: int, eps: float) -> np.ndarray:
    """Self-guided filter (He et al.) on one channel: smooths flat areas, keeps edges whose
    contrast is well above sqrt(eps). Box filters only, so it is fast at any radius."""
    k = (2 * r + 1, 2 * r + 1)
    mean = cv2.boxFilter(p, -1, k)
    var = cv2.boxFilter(p * p, -1, k) - mean * mean
    a = var / (var + eps)
    b = mean - a * mean
    return cv2.boxFilter(a, -1, k) * p + cv2.boxFilter(b, -1, k)


def _norm_blur(x: np.ndarray, w: np.ndarray, sigma: float) -> np.ndarray:
    """Weighted Gaussian average (only where w > 0 counts)."""
    num = cv2.GaussianBlur(x * w, (0, 0), sigma)
    den = cv2.GaussianBlur(w, (0, 0), sigma)
    return num / np.maximum(den, 1e-6)


def retouch(fg: np.ndarray, alpha: np.ndarray, face: FaceData, offset: tuple[int, int],
            strength: str) -> tuple[np.ndarray, dict]:
    """The studio retouch of the person's colours `fg` (RGB 0-1, float32, crop-box sized).

    1. skin smoothing: self-guided filter, then part of the fine texture put back; skin only
       (eyes, brows, lips, hair never touched).
    2. even, brighter face light: the face's own shadows lifted towards its 75th-percentile
       light (large-scale only), then a brightness lift that rolls off in the highlights.
    3. under-eye shadows lifted towards the cheek below.
    4. gentle S-curve contrast and clarity (local contrast), clarity weaker on skin.
    5. eye whites: less red / yellow, a little lighter.
    6. warm, natural skin colour; 7. vibrance (muted colours more than strong ones).
    Returns (new fg, report).
    """
    p = strength_params(strength)
    h, w = alpha.shape
    fw = float(face.box.width)
    fg = np.clip(fg.astype(np.float32), 0.0, 1.0)
    person = np.clip(alpha, 0.0, 1.0).astype(np.float32)
    lab = cv2.cvtColor(fg, cv2.COLOR_RGB2LAB)            # L 0-100, a/b about -128..127
    feats = feature_mask(face, (h, w), offset, max(1, int(round(config.STUDIO_FEATURE_PAD_FACE * fw))))
    skin = skin_mask(lab, alpha, face, offset, feats)

    # 1. smoothing (RGB together, so colour blotches go too)
    r = max(2, int(round(config.STUDIO_SMOOTH_RADIUS_FACE * fw)))
    smooth = np.dstack([_guided_self(fg[..., c], r, config.STUDIO_SMOOTH_EPS) for c in range(3)])
    ts = max(0.6, config.STUDIO_TEXTURE_SIGMA_FACE * fw)
    texture = fg - cv2.GaussianBlur(fg, (0, 0), ts)       # pores, fine skin texture
    smooth = smooth + p["texture_keep"] * (texture - (smooth - cv2.GaussianBlur(smooth, (0, 0), ts)))
    k = (p["smooth"] * skin)[..., None]
    fg = np.clip(fg + k * (smooth - fg), 0.0, 1.0)
    lab = cv2.cvtColor(fg, cv2.COLOR_RGB2LAB)
    L = lab[..., 0]

    L0 = L.copy()
    # 2. even, bright face light (skin and a soft margin around it)
    skin_wide = _feather((skin > 0.3).astype(np.float32), 0.03 * fw) * person
    lit = skin > 0.5
    if lit.sum() > 50:
        illum = _norm_blur(L, lit.astype(np.float32), config.STUDIO_LIGHT_SIGMA_FACE * fw)
        ref = float(np.percentile(illum[lit], 75))
        L = L + p["face_light"] * np.maximum(ref - illum, 0.0) * skin_wide
    L = L + p["bright"] * (100.0 - L) * skin_wide

    # 3. under the eyes: lift towards the cheek's brightness just below
    depth = config.STUDIO_UNDER_EYE_DEPTH_FACE * fw
    under_lift = 0.0
    for lid, eye in ((LOWER_LID_RIGHT, EYE_RIGHT), (LOWER_LID_LEFT, EYE_LEFT)):
        pts = _pts(face, lid, offset)
        # The band from the lower lid down by `depth`; the cheek reference a little below it.
        band = _poly((h, w), np.vstack([pts, (pts + [0, depth])[::-1]]))
        cheek = _poly((h, w), np.vstack([pts + [0, 1.4 * depth], (pts + [0, 2.2 * depth])[::-1]])).astype(bool)
        cheek &= skin > 0.5
        if cheek.sum() < 10:
            continue
        target = float(np.median(L[cheek]))
        # Soft band, but never on the eye itself.
        m = _feather(band, 0.25 * depth) * (1.0 - _feather(_poly((h, w), _pts(face, eye, offset)), 1.0))
        gap = np.maximum(target - L, 0.0)
        L = L + p["under_eye"] * gap * m
        under_lift = max(under_lift, float((p["under_eye"] * gap * m).max()))

    # Skin-tone guard: the light steps may brighten the skin overall by at most max_skin_dL
    # (median over clear skin); a larger rise is scaled down. Lifting shadows is the goal,
    # lightening someone's complexion is not.
    skin_dl = 0.0
    if lit.sum() > 50:
        skin_dl = float(np.median((L - L0)[lit]))
        if skin_dl > p["max_skin_dL"]:
            L = L0 + (L - L0) * (p["max_skin_dL"] / skin_dl)
            under_lift *= p["max_skin_dL"] / skin_dl

    # 4. contrast (S-curve on L) and clarity (local contrast; weaker on skin)
    x = np.clip(L / 100.0, 0.0, 1.0)
    mid = 1.0 - np.abs(2.0 * x - 1.0)                     # 1 at mid-grey, 0 at black / white
    L = L + 100.0 * p["contrast"] * (x - 0.5) * mid * person
    detail = L - cv2.GaussianBlur(L, (0, 0), 0.04 * fw)
    L = L + p["clarity"] * detail * mid * person * (1.0 - 0.7 * skin)

    a, b = lab[..., 1], lab[..., 2]
    # 5. eye whites
    sclera = sclera_mask(lab, face, (h, w), offset)
    e = p["eye_white"] * sclera
    a = a * (1.0 - e)
    b = b * (1.0 - 0.7 * e)
    L = L + 0.25 * e * np.maximum(88.0 - L, 0.0)

    # 6. warm, natural skin
    a = a + 0.6 * p["warmth"] * skin
    b = b + p["warmth"] * skin

    # 7. vibrance: muted colours gain more chroma than strong ones; little on skin
    c = np.sqrt(a * a + b * b)
    gain = 1.0 + p["vibrance"] * np.clip(1.0 - c / 60.0, 0.0, 1.0) * (1.0 - 0.75 * skin) * person
    a, b = a * gain, b * gain

    out = cv2.cvtColor(np.dstack([np.clip(L, 0.0, 100.0), a, b]).astype(np.float32), cv2.COLOR_LAB2RGB)
    report = {"strength": strength, "skin_share": round(float((skin > 0.5).mean()), 4),
              "eye_white_px": int((sclera > 0.5).sum()), "under_eye_lift_L": round(under_lift, 2),
              "skin_dL_wanted": round(skin_dl, 2), "skin_dL_max": p["max_skin_dL"]}
    return np.clip(out, 0.0, 1.0).astype(np.float32), report


def crisp_alpha(alpha: np.ndarray) -> np.ndarray:
    """Alpha pushed away from 0.5 (STUDIO_EDGE_CONTRAST): a crisp edge without the faint
    fringe of half-transparent pixels. Solid areas (0 or 1) are unchanged."""
    k = config.STUDIO_EDGE_CONTRAST
    return np.clip((alpha - 0.5) * k + 0.5, 0.0, 1.0).astype(np.float32)
