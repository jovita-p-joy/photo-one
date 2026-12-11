"""Studio finish: what a photo studio does to a passport photo, short of retouching.

Only for documents with edits_allowed and a background.target (AE, EU, IN), where the person
is already composited onto a new background. Nothing reshapes the face or body.

At SOURCE resolution, on the person's colours (finish_source), in this order:
  1. tone       gentle white balance from the old wall (only if it is light and nearly grey),
                and a gentle exposure lift from the person's brightest parts; a skin-tone
                guard caps how much the face may change.
  2. colour noise  edge-preserving blur of the colour channels only (detail stays).
  3. grain      the edge band (colours replaced by a smooth estimate) gets the photo's own
                grain back, measured on flat face skin.
  4. light wrap a little of the new background colour on the person's outer edge.
  5. edge softness  the cut-out edge is softened to match how soft the photo itself is
                across the same outline.
After the RESIZE to the output size (sharpen_output):
  6. light sharpening of brightness, away from the outline, then the background is set back
     to exactly the target colour (pure white stays 255,255,255).

The background colour itself comes from the rule file (background.target): white where the
rules say white, light grey only where the rules allow it (EU). All numbers: engine/config.py.
Pure engine code: arrays in, arrays + a report out.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field

import cv2
import numpy as np

from engine import config
from engine.background import colour_band, face_hull_mask, parse_hex
from engine.face import Box, FaceData

# Rec. 709 weights for brightness in LINEAR light (the tone step works in linear light,
# where a gain means "more light", as a camera's exposure does).
_Y709 = np.array([0.2126, 0.7152, 0.0722], np.float32)


@dataclass
class FinishReport:
    """What the finish measured and did, for the engine report (all JSON-ready)."""
    wall_rgb: list[float] | None = None      # old wall's mean colour, linear 0-1 (None: no usable wall)
    wb_used: bool = False                    # False: wall missing, too dark or coloured
    wb_gains: list[float] = field(default_factory=lambda: [1.0, 1.0, 1.0])
    exposure_gain: float = 1.0
    skin_guard_scale: float = 1.0            # 1 = tone applied in full; < 1 = cut back by the guard
    skin_dL: float = 0.0                     # face change after the guard (CIELAB)
    skin_dab: float = 0.0
    photo_edge_sigma: float | None = None    # px, photo's blur across the outline (median)
    alpha_edge_sigma: float | None = None    # px, cut-out edge's blur on the same outline
    edge_soften_sigma: float = 0.0           # px, extra blur given to the cut-out edge
    photo_grain: float = 0.0                 # 0-1, noise measured on the face
    grain_added: float = 0.0                 # 0-1, grain given to the edge band
    studio: dict | None = None               # demo studio retouch report (None: not studio)
    timing_ms: float = 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        for k, v in d.items():
            if isinstance(v, float):
                d[k] = round(v, 4)
            elif isinstance(v, list):
                d[k] = [round(x, 4) for x in v]
        return d


# ------------------------------------------------------------------ helpers


def srgb_to_linear(x: np.ndarray) -> np.ndarray:
    """sRGB 0-1 -> linear light 0-1 (the standard sRGB curve)."""
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * x ** (1 / 2.4) - 0.055).astype(np.float32)


def _lab_mean(rgb01: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Mean CIELAB (L 0-100, a, b) of the masked pixels of an sRGB 0-1 image."""
    lab = cv2.cvtColor(np.ascontiguousarray(rgb01, dtype=np.float32), cv2.COLOR_RGB2Lab)
    return lab[mask].mean(axis=0)


def _disk(radius: int) -> np.ndarray:
    r = max(int(radius), 1)
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _grad(img: np.ndarray) -> np.ndarray:
    gx = cv2.Sobel(img, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(img, cv2.CV_32F, 0, 1, ksize=3)
    return np.sqrt(gx * gx + gy * gy)


def edge_sigma(gray: np.ndarray, mask: np.ndarray, percentile: float | None = None) -> float | None:
    """Blur (Gaussian sigma, px) of the strongest edges of `gray` (float 0-1) inside `mask`.

    Re-blur ratio: a step edge blurred by s has a peak gradient proportional to 1/s; blurring
    it again by r gives 1/sqrt(s^2 + r^2). So the ratio R of the two peaks gives
    s = r / sqrt(R^2 - 1), whatever the edge's contrast. Measured on the strongest
    `percentile` of ridges (default FINISH_EDGE_PERCENTILE: real edges, not noise; 0 = every
    ridge in the mask); the median is returned. None when there are too few edges to measure.
    """
    r = config.FINISH_EDGE_REBLUR_SIGMA
    p = config.FINISH_EDGE_PERCENTILE if percentile is None else percentile
    g1 = _grad(gray)
    g2 = _grad(cv2.GaussianBlur(gray, (0, 0), r))
    # Only the ridge of each edge (a local maximum of the gradient): the formula holds at the
    # peak; pixels beside it would read as a wider (blurrier) edge.
    ridge = mask & (g1 >= cv2.dilate(g1, np.ones((3, 3), np.uint8))) & (g1 > 1e-4)
    vals = g1[ridge]
    if vals.size < 10:
        return None
    sel = ridge & (g1 >= np.percentile(vals, p))
    ratio = g1[sel] / np.maximum(g2[sel], 1e-6)
    ratio = ratio[ratio > 1.0001]
    if ratio.size < 10:
        return None
    return float(np.median(r / np.sqrt(ratio ** 2 - 1.0)))


def outline_sigmas(gray: np.ndarray, alpha: np.ndarray, band: np.ndarray) -> tuple[float | None, float | None]:
    """(photo blur, alpha blur) in px, measured on the person's OUTLINE: the ridge of the
    alpha's gradient, only where the photo shows a real edge there (brightness range across
    a 5 px window >= FINISH_EDGE_MIN_CONTRAST). Photo blur is read on the photo's own edge
    ridge within 2 px of the alpha's (the two need not coincide exactly). Medians over the
    outline; None when fewer than FINISH_EDGE_MIN_POINTS points qualify."""
    k5 = np.ones((5, 5), np.uint8)
    contrast = cv2.dilate(gray, k5) - cv2.erode(gray, k5)
    ga = _grad(alpha)
    a_ridge = band & (ga >= cv2.dilate(ga, np.ones((3, 3), np.uint8))) & (ga > 0.05) \
        & (contrast >= config.FINISH_EDGE_MIN_CONTRAST)
    if a_ridge.sum() < config.FINISH_EDGE_MIN_POINTS:
        return None, None
    near = cv2.dilate(a_ridge.astype(np.uint8), _disk(2)).astype(bool)
    return edge_sigma(gray, near, percentile=0.0), edge_sigma(alpha, a_ridge, percentile=0.0)


def noise_sigma(gray: np.ndarray, mask: np.ndarray, hp_sigma: float | None = None) -> float:
    """Noise level (0-1) of `gray` inside `mask`: robust spread (MAD x 1.4826) of the high-pass
    (gray minus a Gaussian blur of hp_sigma px, default FINISH_GRAIN_HP_SIGMA) on its flattest
    half (lowest gradient), so features like eyes and lips do not count."""
    if mask.sum() < 50:
        return 0.0
    smooth = cv2.GaussianBlur(gray, (0, 0), config.FINISH_GRAIN_HP_SIGMA if hp_sigma is None else hp_sigma)
    hp = gray - smooth
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
    g = np.sqrt(gx * gx + gy * gy)
    flat = mask & (g <= np.percentile(g[mask], 50))
    v = hp[flat]
    if v.size < 50:
        return 0.0
    return float(1.4826 * np.median(np.abs(v - np.median(v))))


# ------------------------------------------------------------------ 1. tone


def tone_gains(image01: np.ndarray, alpha: np.ndarray, face_w: float, face: np.ndarray,
               rep: FinishReport) -> np.ndarray:
    """Per-channel gains (linear light) for white balance x exposure, after the skin guard.
    image01: the ORIGINAL crop, sRGB 0-1 (the wall is only visible there)."""
    lin = srgb_to_linear(image01)
    wb = np.ones(3, np.float32)
    gap = max(1, int(round(config.FINISH_WALL_GAP_FACE * face_w)))
    near = cv2.dilate((alpha >= config.FINISH_WALL_MAX_ALPHA).astype(np.uint8), _disk(gap)).astype(bool)
    wall = ~near
    if wall.mean() >= config.FINISH_WALL_MIN_FRAC:
        c = lin[wall].mean(axis=0)
        rep.wall_rgb = c.tolist()
        grey = float(c.mean())
        cast = float(np.max(np.abs(c / max(grey, 1e-6) - 1.0)))
        # A light, nearly grey wall: its cast is the light's cast. Otherwise: no white balance.
        if float(c @ _Y709) >= config.FINISH_WALL_MIN_LUMA and cast <= config.FINISH_WB_MAX_WALL_CAST:
            full = grey / np.maximum(c, 1e-6)                # gains that make the wall grey
            wb = 1.0 + config.FINISH_WB_STRENGTH * (full - 1.0)
            wb = wb / float(wb @ _Y709)                      # white balance alone: same brightness
            # Clipped last: the limit is a promise (brightness may then move by a hair).
            wb = np.clip(wb, 1 - config.FINISH_WB_MAX_GAIN, 1 + config.FINISH_WB_MAX_GAIN)
            rep.wb_used = True

    person = alpha > 0.95
    exp = 1.0
    if person.sum() >= 50:
        y = lin[person] @ _Y709
        p = float(np.percentile(y, config.FINISH_EXPOSURE_PERCENTILE))
        exp = float(np.clip(config.FINISH_EXPOSURE_TARGET / max(p, 1e-6), 1.0, config.FINISH_EXPOSURE_MAX_GAIN))
    gains = (wb * exp).astype(np.float32)

    # Skin-tone guard: measure the face before / after; scale the correction down if the
    # face would change more than allowed. Gains move linearly towards 1 with the scale.
    scale = 1.0
    if face.sum() >= 50:
        before = _lab_mean(image01, face)

        def change(g: np.ndarray) -> tuple[float, float]:
            after = _lab_mean(linear_to_srgb(lin * g), face)
            return abs(float(after[0] - before[0])), float(np.hypot(*(after[1:] - before[1:])))

        dl, dab = change(gains)
        scale = min(1.0, config.FINISH_SKIN_MAX_DL / max(dl, 1e-6), config.FINISH_SKIN_MAX_DAB / max(dab, 1e-6))
        if scale < 1.0:
            gains = 1.0 + scale * (gains - 1.0)
            # The change is not exactly linear in the gains (sRGB curve, clipping): if the
            # first cut is still over, cut once more in proportion.
            dl, dab = change(gains)
            extra = min(1.0, config.FINISH_SKIN_MAX_DL / max(dl, 1e-6), config.FINISH_SKIN_MAX_DAB / max(dab, 1e-6))
            if extra < 1.0:
                gains = 1.0 + extra * (gains - 1.0)
                scale *= extra
                dl, dab = change(gains)
        rep.skin_dL, rep.skin_dab = dl, dab
    rep.wb_gains = wb.tolist()
    rep.exposure_gain = exp
    rep.skin_guard_scale = scale
    return gains


# ------------------------------------------------------------------ the whole finish


def finish_source(image: np.ndarray, alpha: np.ndarray, foreground: np.ndarray, face: FaceData,
                  crop_box: Box, target_hex: str, studio: str | None = None) -> tuple[np.ndarray, FinishReport]:
    """The finished composite (uint8 RGB, source size) on `target_hex`, and what was done.

    image: original RGB uint8; alpha: the cleaned mask (0-1); foreground: estimate_foreground's
    colours (0-1). Inputs are not modified. Only the model's crop box is worked on: alpha is 0
    outside it, so everything there is background anyway.
    studio: a demo studio retouch strength (engine/studio.py) or None. With it: a neat hair
    silhouette first, the retouch after the colour-noise step, edge colours from inside the
    person (no fringe) and a gentler light wrap.
    """
    t0 = time.perf_counter()
    rep = FinishReport()
    target = np.array(parse_hex(target_hex), np.float32) / 255.0
    h, w = alpha.shape
    x0, y0 = max(0, int(crop_box.x)), max(0, int(crop_box.y))
    x1, y1 = min(w, int(crop_box.x + crop_box.width)), min(h, int(crop_box.y + crop_box.height))
    ys, xs = slice(y0, y1), slice(x0, x1)

    img = image[ys, xs].astype(np.float32) / 255.0
    a = alpha[ys, xs].astype(np.float32)
    fg = foreground[ys, xs].astype(np.float32).copy()
    face_m = face_hull_mask(face, a.shape, offset=(x0, y0))
    face_w = float(face.box.width)
    hair_rep = None
    if studio:
        # Neat hair silhouette first, so every later step (tone, edge band, wrap) sees it.
        from engine.studio import neat_hair
        fg, a, hair_rep = neat_hair(img, fg, a, face, (x0, y0))

    # 1. tone, applied to the person's colours in linear light
    gains = tone_gains(img, a, face_w, face_m, rep)
    fg = linear_to_srgb(srgb_to_linear(fg) * gains)

    # 2. colour noise: blur Cr and Cb only, edge-preserving (lips, eyes keep their edges)
    ycc = cv2.cvtColor(np.ascontiguousarray(fg), cv2.COLOR_RGB2YCrCb)
    for ch in (1, 2):
        ycc[..., ch] = cv2.bilateralFilter(np.ascontiguousarray(ycc[..., ch]), -1,
                                           config.FINISH_CHROMA_SIGMA_COLOR, config.FINISH_CHROMA_SIGMA_PX)
    fg = np.clip(cv2.cvtColor(ycc, cv2.COLOR_YCrCb2RGB), 0.0, 1.0)
    if studio:
        from engine.studio import retouch   # here, not at the top: studio imports rules
        from engine.studio import clean_edge_colours
        fg, rep.studio = retouch(fg, a, face, (x0, y0), studio)
        rep.studio["hair"] = hair_rep
        fg = clean_edge_colours(fg, a, face_w)      # no grey / white fringe on the new white

    # 3. grain: the edge band's colours were replaced by a smooth estimate: give it the
    #    photo's own grain back (measured on flat face skin), same size of grain.
    band = colour_band(a) & (a > 0)
    gray_img = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    inner_face = cv2.erode(face_m.astype(np.uint8), _disk(max(2, int(0.03 * face_w)))).astype(bool)
    rep.photo_grain = min(noise_sigma(gray_img, inner_face), config.FINISH_GRAIN_MAX_SIGMA)
    if rep.photo_grain > 0 and band.any():
        rng = np.random.default_rng(config.FINISH_GRAIN_SEED)
        noise = rng.normal(0.0, 1.0, size=a.shape).astype(np.float32)
        if config.FINISH_GRAIN_CORR_PX > 0:
            # Blurring white noise makes grain of the photo's size; then back to std 1.
            noise = cv2.GaussianBlur(noise, (0, 0), config.FINISH_GRAIN_CORR_PX)
            noise /= max(float(noise.std()), 1e-6)
        n = noise[band] * rep.photo_grain
        fg[band] = np.clip(fg[band] + n[:, None], 0.0, 1.0)   # same on R, G, B: brightness only
        rep.grain_added = rep.photo_grain

    # 4. light wrap: new background colour on the outer edge of the person (not the face);
    #    gentler in studio mode (soft blend into pure white, no visible light fringe).
    sw = max(0.5, config.FINISH_WRAP_WIDTH_FACE * face_w)
    strength = config.STUDIO_WRAP_STRENGTH if studio else config.FINISH_WRAP_STRENGTH
    wrap = strength * (1.0 - cv2.GaussianBlur(a, (0, 0), sw))
    wrap = np.where((a > 0) & ~face_m, wrap, 0.0).astype(np.float32)[..., None]
    fg = fg * (1.0 - wrap) + target * wrap

    # 5. edge softness: soften the cut-out edge to the photo's own sharpness, inside the band
    rep.photo_edge_sigma, rep.alpha_edge_sigma = outline_sigmas(gray_img, a, colour_band(a) & ~face_m)
    a_out = a
    if rep.photo_edge_sigma is not None and rep.alpha_edge_sigma is not None:
        extra = float(np.sqrt(max(0.0, rep.photo_edge_sigma ** 2 - rep.alpha_edge_sigma ** 2)))
        extra = min(extra, config.FINISH_EDGE_MAX_SIGMA_FACE * face_w)
        rep.edge_soften_sigma = extra
        if extra >= 0.3:   # below ~0.3 px a Gaussian changes nothing visible
            soft = cv2.GaussianBlur(a, (0, 0), extra)
            a_out = np.where(colour_band(a), soft, a).astype(np.float32)
    a_out = np.where(a_out < config.FINISH_ALPHA_FLOOR, 0.0, a_out).astype(np.float32)

    # Composite the crop box; outside it the result is the background colour.
    out = np.empty((h, w, 3), np.uint8)
    out[:] = np.rint(target * 255.0).astype(np.uint8)
    blend = fg * a_out[..., None] + target * (1.0 - a_out[..., None])
    out[ys, xs] = np.clip(np.rint(blend * 255.0), 0, 255).astype(np.uint8)
    rep.timing_ms = round((time.perf_counter() - t0) * 1000, 1)
    return out, rep


def sharpen_output(rgb: np.ndarray, alpha_out: np.ndarray, target_rgb: tuple[int, int, int]) -> np.ndarray:
    """Light sharpening AFTER the resize (an unsharp mask on brightness), then the background
    set back to exactly the target colour.

    alpha_out: the mask cropped and resized like the photo. Sharpening is weighted by an
    eroded mask, so the outline itself is not sharpened (that would draw a rim on the new
    background); small differences (noise, grain) are left out by a soft threshold.
    """
    f = rgb.astype(np.float32)
    y = f @ np.array([0.299, 0.587, 0.114], np.float32)
    detail = y - cv2.GaussianBlur(y, (0, 0), config.FINISH_SHARPEN_SIGMA_PX)
    thr = config.FINISH_SHARPEN_THRESHOLD
    detail = np.sign(detail) * np.maximum(np.abs(detail) - thr, 0.0)   # soft threshold
    solid = (alpha_out > 0.98).astype(np.uint8)
    guard = config.FINISH_SHARPEN_EDGE_GUARD_PX
    inner = cv2.erode(solid, _disk(guard)).astype(np.float32)
    # A soft start (no visible seam), but still exactly 0 within `guard` px of the outline.
    weight = cv2.GaussianBlur(cv2.erode(solid, _disk(guard + 2)).astype(np.float32), (0, 0), 1.0) * inner
    f += (config.FINISH_SHARPEN_AMOUNT * detail * weight)[..., None]
    out = np.clip(np.rint(f), 0, 255).astype(np.uint8)
    out[alpha_out < config.FINISH_BG_EXACT_ALPHA] = np.array(target_rgb, np.uint8)
    return out
