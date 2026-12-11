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


def bright_face_scale(skin_L: float) -> float:
    """1 for a face that is not bright, falling to 0 for an already bright one
    (STUDIO_BRIGHT_FACE_L): the lifts must not wash out a well-lit face."""
    lo, hi = config.STUDIO_BRIGHT_FACE_L
    return float(np.clip((hi - skin_L) / (hi - lo), 0.0, 1.0))


def cast_shift(skin_a: float, skin_b: float) -> float:
    """b* to add so the skin's hue is warm enough (STUDIO_SKIN_MIN_B / STUDIO_SKIN_B_PER_A),
    capped at STUDIO_CAST_MAX_DB; 0 when the skin is already warm. A blue / cool light lowers
    b* (yellowness), so the skin looks grey-pink; this puts the warmth back."""
    want = max(config.STUDIO_SKIN_MIN_B, config.STUDIO_SKIN_B_PER_A * skin_a)
    return float(np.clip(want - skin_b, 0.0, config.STUDIO_CAST_MAX_DB))


def cool_glare_fix(lab: np.ndarray, region: np.ndarray, cast_db: float) -> float:
    """Blue cast of a cool light (a window, a daylight lamp) on the hair, in place.

    The skin's cast shift `cast_db` says how cool the light was (0: not cool, nothing done).
    That share of the cap (cast_db / STUDIO_CAST_MAX_DB, x STUDIO_GLARE_FIX) of the blue
    (b* below 0) is taken out of `region` (hair / head covering, 0-1), fully in highlights
    (L* from STUDIO_GLARE_FULL_L up, where reflections carry the light's colour), down to
    STUDIO_GLARE_DARK_SHARE of it in the darks. Only blue pixels move, and only part of the
    way, so a blue head covering stays blue: it just loses the light's cast, like the skin.
    Returns the share removed in highlights."""
    share = config.STUDIO_GLARE_FIX * float(np.clip(cast_db / config.STUDIO_CAST_MAX_DB, 0.0, 1.0))
    if share <= 0:
        return 0.0
    L, b = lab[..., 0], lab[..., 2]
    by_light = np.clip(L / config.STUDIO_GLARE_FULL_L, config.STUDIO_GLARE_DARK_SHARE, 1.0)
    lab[..., 2] = b - share * by_light * region * np.minimum(b, 0.0)
    return share


def black_point(L: np.ndarray, person: np.ndarray, skin: np.ndarray, share: float) -> tuple[np.ndarray, float]:
    """Darkest part of the person (hair, pupils) taken down towards STUDIO_BLACK_L: a flat
    photo (dim light, haze) has no real black. Curve: L - d * g, with g = 1 at the old black
    point and below, ((pivot - L) / (pivot - black))^1.5 between, 0 from the pivot up; it is
    increasing in L for any d (each term rises with L), so tones never swap order. On skin
    only STUDIO_BLACK_SKIN_SHARE of it. Returns (L, d)."""
    on = person > 0.95
    if on.sum() < 50:
        return L, 0.0
    black = float(np.percentile(L[on], config.STUDIO_BLACK_PERCENTILE))
    d = share * float(np.clip(black - config.STUDIO_BLACK_L, 0.0, config.STUDIO_BLACK_MAX_DL))
    if d <= 0:
        return L, 0.0
    pivot = black + config.STUDIO_BLACK_PIVOT_DL
    g = np.clip((pivot - L) / (pivot - black), 0.0, 1.0) ** 1.5
    # `skin` here also carries the lips (see retouch): they are not to turn dark either.
    weight = person * (1.0 - (1.0 - config.STUDIO_BLACK_SKIN_SHARE) * skin)
    return np.maximum(L - d * g * weight, 0.0), d


def retouch(fg: np.ndarray, alpha: np.ndarray, face: FaceData, offset: tuple[int, int],
            strength: str) -> tuple[np.ndarray, dict]:
    """The studio retouch of the person's colours `fg` (RGB 0-1, float32, crop-box sized).

    1. skin smoothing: self-guided filter, then part of the fine texture put back; skin only
       (eyes, brows, lips, hair never touched).
    1b. light correction: a cool / blue cast taken out (skin back to a warm hue), and a black
       point (no flat, grey look).
    2. even, brighter face light: the face's own shadows lifted towards its 75th-percentile
       light (large-scale only), then a brightness lift that rolls off in the highlights;
       both less, down to none, on a face that is already bright.
    3. under-eye shadows lifted towards the skin around them.
    4. gentle S-curve contrast around the face's own brightness, and clarity (local
       contrast), clarity weaker on skin.
    5. eye whites: clean (never blue), less red / yellow, a little lighter.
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
    lit = skin > 0.5
    has_skin = lit.sum() > 50
    skin_L = float(np.median(L[lit])) if has_skin else 50.0

    # The skin as a SMOOTH zone (feathered over 0.03 face widths) for the steps below: the
    # per-pixel skin weight is noisy, and a tone change that follows it shows as blotches
    # and thin lines (at the hairline).
    skin_wide = _feather((skin > 0.3).astype(np.float32), 0.03 * fw) * person

    # 1b. light correction. Cast: a b* shift on the skin zone: with mixed light (cool window
    #     on the face, warm lamp on the clothes) shifting the whole person would turn a grey
    #     top beige. Less on dark skin (shadows would turn olive), as a white balance does.
    db = cast_shift(float(np.median(lab[..., 1][lit])), float(np.median(lab[..., 2][lit]))) if has_skin else 0.0
    if db > 0:
        lab[..., 2] += db * skin_wide * np.clip(L / max(skin_L, 1.0), 0.5, 1.0)
    #     Blue cast on the hair / head covering: solid, outside the skin zone, not a feature,
    #     above the chin (smooth weights, so no line where it meets the skin).
    chin_y = int(round(face.key_points.chin.y - offset[1]))
    hair_region = (alpha > 0.95) * (1.0 - skin_wide) * (1.0 - _feather(feats, 0.01 * fw))
    hair_region[max(0, chin_y):, :] = 0.0
    glare_b = cool_glare_fix(lab, hair_region.astype(np.float32), db)   # share of the hair's blue taken out
    lips = _feather(_poly((h, w), _pts(face, LIPS, offset)), max(1.0, 0.01 * fw))
    L, black_dl = black_point(L, person, np.maximum(skin_wide, lips), p["black"])
    skin_L_after_black = float(np.median(L[lit])) if has_skin else skin_L

    L0 = L.copy()
    # 2. even, bright face light (skin and a soft margin around it: skin_wide)
    # Measured on the face as it came in (before the black point): "already bright" means
    # the photo's light, not our curve.
    light_scale = bright_face_scale(skin_L)
    if has_skin:
        illum = _norm_blur(L, lit.astype(np.float32), config.STUDIO_LIGHT_SIGMA_FACE * fw)
        ref = float(np.percentile(illum[lit], 75))
        L = L + light_scale * p["face_light"] * np.maximum(ref - illum, 0.0) * skin_wide
    L = L + light_scale * p["bright"] * (100.0 - L) * skin_wide

    # 3. under the eyes: lift towards the SURROUNDING skin's brightness, per pixel (an average
    #    of clear skin outside the band, so the lift never makes it brighter than the skin
    #    around it), with a very soft blend (no visible patch).
    depth = config.STUDIO_UNDER_EYE_DEPTH_FACE * fw
    under_lift = 0.0
    eyes = np.zeros((h, w), np.uint8)
    bands = np.zeros((h, w), np.uint8)
    for lid, eye in ((LOWER_LID_RIGHT, EYE_RIGHT), (LOWER_LID_LEFT, EYE_LEFT)):
        pts = _pts(face, lid, offset)
        bands |= _poly((h, w), np.vstack([pts, (pts + [0, depth])[::-1]]))   # lid down by `depth`
        eyes |= _poly((h, w), _pts(face, eye, offset))
    if bands.any() and p["under_eye"] > 0:
        around = ((skin > 0.5) & ~cv2.dilate(bands, np.ones((3, 3), np.uint8), iterations=2).astype(bool)
                  & ~eyes.astype(bool)).astype(np.float32)
        surround = _norm_blur(L, around, 0.8 * depth)
        m = _feather(bands, 0.5 * depth) * (1.0 - _feather(eyes, 0.1 * depth)) * (skin > 0.2)
        lift = p["under_eye"] * np.maximum(surround - L, 0.0) * m
        L = L + lift
        under_lift = float(lift.max())

    # Skin-tone guard: the light steps may brighten the skin overall by at most max_skin_dL
    # (median over clear skin); a larger rise is scaled down. Lifting shadows is the goal,
    # lightening someone's complexion is not.
    skin_dl = 0.0
    if has_skin:
        skin_dl = float(np.median((L - L0)[lit]))
        if skin_dl > p["max_skin_dL"]:
            L = L0 + (L - L0) * (p["max_skin_dL"] / skin_dl)
            under_lift *= p["max_skin_dL"] / skin_dl

    # 4. contrast (S-curve on L) and clarity (local contrast; weaker on skin). The S-curve
    #    pivots on the face's median: tones above it get lighter, below darker, the face's
    #    own level stays (a pivot at mid-grey would darken every dark-skinned face).
    x = np.clip(L / 100.0, 0.0, 1.0)
    mid = 1.0 - np.abs(2.0 * x - 1.0)                     # 1 at mid-grey, 0 at black / white
    pivot = float(np.median(L[lit])) / 100.0 if has_skin else 0.5
    L = L + 100.0 * p["contrast"] * (x - pivot) * mid * person
    detail = L - cv2.GaussianBlur(L, (0, 0), 0.04 * fw)
    L = L + p["clarity"] * detail * mid * person * (1.0 - 0.7 * skin)

    a, b = lab[..., 1], lab[..., 2]
    # 5. eye whites
    sclera = sclera_mask(lab, face, (h, w), offset)
    e = p["eye_white"] * sclera
    a = a * (1.0 - e)
    # b* to STUDIO_EYE_WHITE_B: a blue tint (b below it) fully, at every strength (cool
    # light, or the cast shift above not reaching them); yellowness by the strength.
    tb = config.STUDIO_EYE_WHITE_B
    b = b + np.where(b < tb, sclera, 0.7 * e) * (tb - b)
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
              "skin_L_in": round(skin_L, 1), "bright_lift_scale": round(light_scale, 2),
              "cast_db": round(db, 2), "black_dL": round(black_dl, 2),
              "hair_blue_removed": round(glare_b, 2),
              "skin_L_after_black": round(skin_L_after_black, 1),
              "eye_white_px": int((sclera > 0.5).sum()), "under_eye_lift_L": round(under_lift, 2),
              "skin_dL_wanted": round(skin_dl, 2), "skin_dL_max": p["max_skin_dL"]}
    return np.clip(out, 0.0, 1.0).astype(np.float32), report


def clean_edge_colours(fg: np.ndarray, alpha: np.ndarray, fw: float) -> np.ndarray:
    """Edge pixels (0 < alpha < STUDIO_EDGE_SOLID_ALPHA) take the colour of the solid person
    just inside them (an average over solid pixels nearby): no grey or white fringe from the
    old wall on the new white, while alpha keeps the soft natural edge."""
    solid = (alpha >= config.STUDIO_EDGE_SOLID_ALPHA).astype(np.float32)
    if solid.sum() < 10:
        return fg
    sigma = max(1.0, config.STUDIO_EDGE_COLOUR_SIGMA_FACE * fw)
    num = cv2.GaussianBlur(fg * solid[..., None], (0, 0), sigma)
    den = cv2.GaussianBlur(solid, (0, 0), sigma)[..., None]
    inner = num / np.maximum(den, 1e-6)
    # Weight: 1 for clearly see-through edge pixels, 0 at solid; only where an inside colour
    # was found nearby.
    t = np.clip((config.STUDIO_EDGE_SOLID_ALPHA - alpha) / config.STUDIO_EDGE_SOLID_ALPHA * 2.0, 0.0, 1.0)
    t = (t * (alpha > 0) * (den[..., 0] > 0.02))[..., None]
    return (fg * (1.0 - t) + inner * t).astype(np.float32)


def _disk(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _hair_bordered(labels: np.ndarray, k: int, stats: np.ndarray, hair_like: np.ndarray,
                   alpha: np.ndarray, ring_px: int = 3) -> bool:
    """Is component k bordered by hair? Of the pixels just around it that are not background,
    at least STUDIO_WALL_HAIR_BORDER must be hair-coloured. The wall seen through curls is
    bordered by strands; a white shirt on a white wall is bordered by skin and fabric."""
    x, y, w, h = stats[k, :4]
    x0, y0 = max(0, x - ring_px), max(0, y - ring_px)
    x1, y1 = min(labels.shape[1], x + w + ring_px), min(labels.shape[0], y + h + ring_px)
    comp = (labels[y0:y1, x0:x1] == k).astype(np.uint8)
    ring = cv2.dilate(comp, np.ones((2 * ring_px + 1, 2 * ring_px + 1), np.uint8)).astype(bool) & ~comp.astype(bool)
    person = ring & (alpha[y0:y1, x0:x1] > 0.5)
    if person.sum() < 5:
        return True                               # surrounded by background: a loose glint
    return float(hair_like[y0:y1, x0:x1][person].mean()) >= config.STUDIO_WALL_HAIR_BORDER


def region_grow(region: np.ndarray, r: int) -> np.ndarray:
    return cv2.dilate(region.astype(np.uint8), _disk(r)).astype(bool)


def neat_hair(image01: np.ndarray, fg: np.ndarray, alpha: np.ndarray, face: FaceData,
              offset: tuple[int, int]) -> tuple[np.ndarray, np.ndarray, dict]:
    """A neat, solid hair silhouette (studio look), in the hair region only.

    image01: the photo (0-1) for the old wall's colour; fg / alpha: the person's colours and
    mask (crop-box sized). Returns (fg, alpha, report).
    1. Hair region: where hair-coloured solid pixels are dense; the face hull grown by
       STUDIO_FACE_PROTECT_FACE (face, ears) is never changed, nor clothes (not hair-coloured).
    2. Silhouette there: opening (frizz, loose curls go), closing and hole filling (the gaps
       between curls close), a smoothed outline, then a soft edge.
       Before that, old wall kept inside the mask next to the hair (wall-coloured, reaching the
       real background across thin strands: glints, a patch in the curls below the chin)
       becomes background.
    3. Repaint the pixels that became hair with the nearby hair colour.
    """
    from engine.background import face_hull_mask

    h, w = alpha.shape
    fw = float(face.box.width)
    px = lambda k: max(1, int(round(k * fw)))                     # noqa: E731  face widths -> px
    report = {"hair_region_px": 0, "filled_px": 0, "removed_px": 0, "glint_px": 0}
    protect = cv2.dilate(face_hull_mask(face, (h, w), offset).astype(np.uint8),
                         _disk(px(config.STUDIO_FACE_PROTECT_FACE))).astype(bool)
    lab = cv2.cvtColor(np.ascontiguousarray(fg, np.float32), cv2.COLOR_RGB2LAB)
    solid = alpha > 0.95
    # Hair colour: solid pixels above the eyes, outside the protected face (the top of the head).
    kp = face.key_points
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2 - offset[1]
    top = solid & ~protect
    top[int(max(0, eye_y)):, :] = False
    if top.sum() < 50:
        return fg, alpha, report
    hair_lab = np.median(lab[top], axis=0)
    hair_like = solid & (np.linalg.norm(lab - hair_lab, axis=2) < config.STUDIO_HAIR_COLOUR_DIST)
    density = cv2.GaussianBlur(hair_like.astype(np.float32), (0, 0), config.STUDIO_HAIR_REGION_SIGMA_FACE * fw)
    region = (density >= config.STUDIO_HAIR_REGION_MIN) & ~protect
    if region.sum() < 50:
        return fg, alpha, report
    report["hair_region_px"] = int(region.sum())

    # 2. old wall kept inside the mask (seen through curls, or a patch below the chin): wall
    #    coloured, lighter than the hair, nearly grey, AND reaching the real background
    #    within STUDIO_WALL_TOUCH_FACE (across thin strands). That last test keeps a white
    #    pattern on dark clothes (enclosed by fabric) safe. It becomes background; the
    #    closing below fills the small gaps again with hair.
    keep_open = np.zeros((h, w), bool)        # removed wall areas too big to fill with hair
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    # Grey and clearly lighter than the hair: a wall seen through curls is shaded by them, so
    # its lightness varies a lot (48-85 L* on the phone photo); its colour does not.
    # (No per-pixel hair-region test: a wide loop's middle is far from any strand. Each area
    # must instead be bordered by hair, see _hair_bordered.)
    wall_like = ((alpha > 0.05) & ~protect
                 & (lab[..., 0] > max(hair_lab[0] + config.STUDIO_GLINT_MIN_DL, config.STUDIO_WALL_MIN_L))
                 & (chroma < config.STUDIO_GLINT_MAX_CHROMA))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(wall_like.astype(np.uint8), connectivity=8)
    areas = stats[:, cv2.CC_STAT_AREA]
    big = areas > (config.STUDIO_HAIR_HOLE_MAX_FACE * fw) ** 2
    big[0] = False
    removed = np.zeros((h, w), bool)
    # Repeated: wall that reaches the background only through a just-removed area goes next.
    for _ in range(config.STUDIO_WALL_PASSES):
        wall_px = alpha < 0.05
        if wall_px.sum() < 50 or n < 2:
            break
        near_bg = cv2.dilate(wall_px.astype(np.uint8), _disk(px(config.STUDIO_WALL_TOUCH_FACE))).astype(bool)
        touching = np.unique(labels[near_bg & wall_like & (alpha > 0.05)])
        max_area = (config.STUDIO_WALL_MAX_FACE * fw) ** 2      # never a whole piece of clothing
        touching = [k for k in touching if k > 0 and areas[k] <= max_area
                    and _hair_bordered(labels, k, stats, hair_like, alpha)]
        wall = np.isin(labels, touching) & (alpha > 0.05)
        if not wall.any():
            break
        removed |= wall
        # A big area of wall (a loop of curls) stays open: filling it would paint a flat
        # blob. Tiny glints may be closed over with hair.
        keep_open |= wall & big[labels]
        alpha = np.where(wall, 0.0, alpha).astype(np.float32)
    report["glint_px"] = int(removed.sum())

    # 3. silhouette
    binary = (alpha > 0.5).astype(np.uint8)
    opened = cv2.morphologyEx(binary, cv2.MORPH_OPEN, _disk(px(config.STUDIO_HAIR_OPEN_FACE)))
    from engine.background import close_mask           # zero-padded: the border is not person
    closed = close_mask(opened, px(config.STUDIO_HAIR_CLOSE_FACE))
    # Holes in the person: background the TOP of the picture cannot reach (flood fill from a
    # padded row above). Sides and bottom are padded as person: hair cut off by the photo's
    # edge can leave a gap that opens only onto that edge, and it is still a hole in the hair
    # (it is filled only inside the hair region below).
    padded = np.pad(closed, ((1, 1), (1, 1)), constant_values=1)
    padded[0, :] = 0
    flood = padded.copy()
    cv2.floodFill(flood, None, (0, 0), 1)
    holes = ((padded == 0) & (flood == 0))[1:-1, 1:-1].astype(np.uint8)
    # Only small holes (gaps between curls); a big loop of curls stays open, showing white
    # like a real gap does. Filling it would paint a flat blob of "hair".
    n, labels, stats, _ = cv2.connectedComponentsWithStats(holes, connectivity=8)
    small = np.zeros(n, bool)
    small[1:] = stats[1:, cv2.CC_STAT_AREA] <= (config.STUDIO_HAIR_HOLE_MAX_FACE * fw) ** 2
    closed = (closed.astype(bool) | small[labels]).astype(np.uint8)
    # Apply only in the hair region (grown by the closing size: gaps are just outside hair).
    work = cv2.dilate(region.astype(np.uint8), _disk(px(config.STUDIO_HAIR_CLOSE_FACE))).astype(bool) & ~protect
    smooth = cv2.GaussianBlur(closed.astype(np.float32), (0, 0), max(0.5, config.STUDIO_HAIR_SMOOTH_FACE * fw))
    sil = np.where(work, smooth > 0.5, binary.astype(bool)) & ~keep_open
    soft = cv2.GaussianBlur(sil.astype(np.float32), (0, 0), max(0.5, config.STUDIO_HAIR_EDGE_FACE * fw))
    new_alpha = np.where(work, soft, alpha).astype(np.float32)
    report["filled_px"] = int((work & sil & ~binary.astype(bool)).sum())
    report["removed_px"] = int((work & ~sil & binary.astype(bool)).sum())

    # 4. repaint the pixels that became hair (gaps closed, wall removed then refilled) with
    #    the nearby hair colour
    repaint = work & sil & (alpha < 0.95)
    if repaint.any():
        src = hair_like.astype(np.float32)
        sigma = max(1.0, 0.03 * fw)
        num = cv2.GaussianBlur(fg * src[..., None], (0, 0), sigma)
        den = cv2.GaussianBlur(src, (0, 0), sigma)
        local = num / np.maximum(den[..., None], 1e-6)
        ok = repaint & (den > 0.01)
        fg = fg.copy()
        fg[ok] = local[ok]
    return fg.astype(np.float32), new_alpha, report
