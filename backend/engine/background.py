"""Background removal: cut the person out and put them on a solid colour.

Pipeline (each step is a function below, so it can be tested and timed alone):
1. head_crop_box   - a head-and-shoulders crop around the face found by measure_face.
2. predict_alpha   - run the segmentation model (BiRefNet / IS-Net, ONNX) on that crop
                     at 1024 px, then upscale only the mask back to crop size.
3. clean_mask      - keep only the region containing the face, fill holes, soften the
                     edge, refine it against the photo (refine_edge: guided filter + halo
                     fix), make the interior fully opaque.
4. estimate_foreground - fix colour spill (old background showing through hair edges),
                     only in a thin band along the edge.
5. composite       - blend onto the new background colour.

Pure engine code: no web imports. All numbers come from engine/config.py.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import asdict, dataclass, field

import cv2
import numpy as np

from engine import config
from engine.face import Box, FaceData, FaceMeasurement, ModelNotFoundError

# ------------------------------------------------------------ result types


@dataclass(frozen=True)
class BackgroundFlags:
    """Numbers that say how much to trust the cut-out (later used by validation)."""
    uncertain_edge_frac: float     # share of edge-band pixels with alpha in UNCERTAIN_LOW..HIGH
    removed_blob_frac: float       # share of the model's foreground removed as "not the person"
    touches_top: bool              # person reaches image row 0 (head may be cut off)
    touches_crop_top: bool         # person reaches the top of our crop (crop may have cut hair)
    face_fg_frac: float            # share of the face area that is foreground
    face_fully_foreground: bool    # face_fg_frac >= FACE_FG_MIN_FRAC
    holes_filled_px: int           # pixels set to foreground by hole filling

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BackgroundResult:
    alpha: np.ndarray = field(repr=False)  # float32 H x W, 0-1, full image size
    crop_box: Box                          # where the model ran (integer pixel box)
    flags: BackgroundFlags
    timing_ms: dict[str, float]
    model: str


# ---------------------------------------------------------- model sessions

_sessions: dict[str, object] = {}
_session_lock = threading.Lock()


def get_bg_session(model: str | None = None):
    """Create the ONNX Runtime session for `model` on first use and reuse it afterwards.

    Loading BiRefNet takes seconds, so it must not happen per photo. ONNX Runtime's
    run() is safe to call from several threads at once, so (unlike MediaPipe) no lock is
    needed around inference, only around creation.
    """
    model = model or config.BG_MODEL
    if model in _sessions:
        return _sessions[model]
    if model not in config.BG_MODELS:
        raise ValueError(f"unknown background model {model!r}; choose from {sorted(config.BG_MODELS)}")
    with _session_lock:
        if model not in _sessions:  # another thread may have created it while we waited
            path = config.BG_MODELS[model]["file"]
            if not path.exists():
                raise ModelNotFoundError(
                    f"Background model not found at {path}. "
                    f"Run: python scripts/download_models.py --only {path.name} (from backend/)"
                )
            import onnxruntime as ort  # imported here so importing this module stays cheap

            so = ort.SessionOptions()
            if model in config.BG_LOW_MEMORY_MODELS:
                so.enable_cpu_mem_arena = False   # free each buffer after use (see config)
                so.enable_mem_pattern = False
            _sessions[model] = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
            # The colour-spill step's one-off load also belongs to "model loading".
            warm_up_foreground()
    return _sessions[model]


def release_bg_session(model: str | None = None) -> None:
    """Drop a cached session to free its memory (BiRefNet needs several GB). For tools
    such as the benchmark that load one model after another; the API never calls this."""
    with _session_lock:
        _sessions.pop(model or config.BG_MODEL, None)


def bg_model_available(model: str | None = None) -> bool:
    return config.BG_MODELS[model or config.BG_MODEL]["file"].exists()


# ---------------------------------------------------------------- 1. crop


def head_crop_box(face: FaceData, width: int, height: int, studio: bool = False) -> Box:
    """Head-and-shoulders box around the face, clamped to the image, in whole pixels.
    studio: reaches further down and out (the studio portrait goes to mid-chest)."""
    b = face.box
    side = config.STUDIO_BG_CROP_SIDE_FACTOR if studio else config.CROP_SIDE_FACTOR
    bottom = config.STUDIO_BG_CROP_BOTTOM_FACTOR if studio else config.CROP_BOTTOM_FACTOR
    x0 = b.x - side * b.width
    x1 = b.x + b.width + side * b.width
    y0 = b.y - config.CROP_TOP_FACTOR * b.height
    y1 = b.y + b.height + bottom * b.height
    x0, y0 = max(0, int(np.floor(x0))), max(0, int(np.floor(y0)))
    x1, y1 = min(width, int(np.ceil(x1))), min(height, int(np.ceil(y1)))
    return Box(x0, y0, x1 - x0, y1 - y0)


def _slices(box: Box) -> tuple[slice, slice]:
    return slice(int(box.y), int(box.y + box.height)), slice(int(box.x), int(box.x + box.width))


# ------------------------------------------------------------- 2. predict


def predict_alpha(crop: np.ndarray, model: str | None = None) -> tuple[np.ndarray, dict[str, float]]:
    """Run the segmentation model on an RGB crop; return (alpha float32 at crop size, timings).

    The model takes exactly 1024 x 1024. Instead of squashing the crop to a square
    (what rembg does, which distorts the head), we shrink it so its long side is 1024
    and pad the short side by repeating the edge pixels. Only the 1024 px mask is then
    upscaled back to the crop size, which is much cheaper than running the model at full size.
    """
    model = model or config.BG_MODEL
    spec = config.BG_MODELS[model]
    session = get_bg_session(model)
    timing: dict[str, float] = {}

    t = time.perf_counter()
    h, w = crop.shape[:2]
    size = config.MODEL_INPUT
    scale = size / max(h, w)
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC  # AREA = best quality when shrinking
    small = cv2.resize(crop, (nw, nh), interpolation=interp)
    # Pad evenly on both sides so the person stays centred, as in the training images.
    left, top = (size - nw) // 2, (size - nh) // 2
    padded = cv2.copyMakeBorder(small, top, size - nh - top, left, size - nw - left, cv2.BORDER_REPLICATE)

    # Same normalisation as rembg: divide by the image's own maximum (not 255), then
    # subtract mean / divide by std per channel; layout 1 x 3 x H x W.
    x = padded.astype(np.float32) / max(float(padded.max()), 1e-6)
    x = (x - np.array(spec["mean"], np.float32)) / np.array(spec["std"], np.float32)
    x = x.transpose(2, 0, 1)[None]
    timing["preprocess"] = _ms(t)

    t = time.perf_counter()
    out = session.run(None, {session.get_inputs()[0].name: x})[0]
    timing["model"] = _ms(t)

    t = time.perf_counter()
    pred = out[0, 0].astype(np.float32)
    if spec["sigmoid"]:
        pred = 1.0 / (1.0 + np.exp(-pred))  # logits -> 0-1
    # Stretch to the full 0-1 range, as rembg does. Safe because we only run on crops that
    # contain a detected face, so there is always real foreground and background.
    lo, hi = float(pred.min()), float(pred.max())
    pred = (pred - lo) / max(hi - lo, 1e-6)
    pred = pred[top:top + nh, left:left + nw]                 # remove the padding
    alpha = cv2.resize(pred, (w, h), interpolation=cv2.INTER_LINEAR)
    timing["upscale"] = _ms(t)
    return np.clip(alpha, 0.0, 1.0), timing


# ---------------------------------------------------------- 3. clean mask


def face_hull_mask(face: FaceData, shape: tuple[int, int], offset: tuple[int, int] = (0, 0)) -> np.ndarray:
    """Boolean mask of the convex hull of the 478 face landmarks (chin to forehead,
    cheek to cheek). offset = (x, y) of the array's top-left corner in the full image."""
    pts = np.array([(p[0] - offset[0], p[1] - offset[1]) for p in face.landmarks], dtype=np.float32)
    hull = cv2.convexHull(pts).astype(np.int32)
    m = np.zeros(shape, np.uint8)
    cv2.fillConvexPoly(m, hull, 1)
    return m.astype(bool)


@dataclass
class Zones:
    """Where hair-style and shoulder-style edge treatment apply (crop-sized arrays).

    hair:     rows above the chin, outside the face landmark hull (hair, hijab, ears). Holes
              here are closed and old-wall pixels recoloured.
    shoulder: 0-1 weight, 0 above SHOULDER_BELOW_CHIN eye-to-chin distances below the chin,
              rising to 1 over SHOULDER_RAMP of that distance (a soft seam, not a hard row).
    face:     the landmark hull: never recoloured, never thinned.
    top:      rows above the eye line, outside the hull: the top of the head (convex).
    face_w:   face width in px (sizes given in face widths are scaled with it).
    """
    hair: np.ndarray
    shoulder: np.ndarray
    face: np.ndarray
    top: np.ndarray | None = None
    face_w: float = 0.0


def zones(face: FaceData, shape: tuple[int, int], offset: tuple[int, int] = (0, 0)) -> Zones:
    """Zones for an array of `shape` whose top-left is `offset` (x, y) in the full image."""
    h, w = shape
    kp = face.key_points
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2 - offset[1]
    chin_y = kp.chin.y - offset[1]
    d = max(chin_y - eye_y, 1.0)
    rows = np.arange(h, dtype=np.float32)[:, None]
    hull = face_hull_mask(face, shape, offset)
    hair = np.broadcast_to(rows < chin_y, shape) & ~hull
    start = chin_y + config.SHOULDER_BELOW_CHIN * d
    ramp = np.clip((rows - start) / max(config.SHOULDER_RAMP * d, 1.0), 0.0, 1.0)
    shoulder = np.broadcast_to(ramp, shape).astype(np.float32)
    top = np.broadcast_to(rows < eye_y, shape) & ~hull
    return Zones(hair, shoulder, hull, top, float(face.box.width))


def model_px(crop_shape: tuple[int, int]) -> float:
    """Image pixels per model-mask pixel for a crop (the mask is predicted at MODEL_INPUT on
    the long side and upscaled), at least 1. Edge sizes are set in model pixels and scaled
    with this, so a 4000 px photo gets the same edge as a 1000 px one, relative to the head."""
    return max(max(crop_shape) / config.MODEL_INPUT, 1.0)


@dataclass(frozen=True)
class CleanStats:
    removed_blob_frac: float
    holes_filled_px: int
    uncertain_edge_frac: float


def _disk(radius: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def edge_band(binary: np.ndarray, radius: int) -> np.ndarray:
    """Pixels within `radius` px of the person's outline (dilated minus eroded mask)."""
    b = binary.astype(np.uint8)
    k = _disk(radius)
    return cv2.dilate(b, k).astype(bool) & ~cv2.erode(b, k).astype(bool)


def _luma(rgb01: np.ndarray) -> np.ndarray:
    """Perceived brightness (0-1) of an RGB float image, standard Rec. 601 weights."""
    return rgb01 @ np.array([0.299, 0.587, 0.114], np.float32)


def _band_slices(band: np.ndarray, pad: int) -> tuple[slice, slice] | None:
    """Bounding box of the True pixels in `band`, grown by `pad` px and clamped to the array.
    Steps that only change band pixels run on this box instead of the whole crop (speed)."""
    rows, cols = np.flatnonzero(band.any(axis=1)), np.flatnonzero(band.any(axis=0))
    if rows.size == 0:
        return None
    h, w = band.shape
    return (slice(max(0, rows[0] - pad), min(h, rows[-1] + pad + 1)),
            slice(max(0, cols[0] - pad), min(w, cols[-1] + pad + 1)))


# Local colours are smooth, so they are averaged at 1/4 size: ~16x less work, same result.
_COLOUR_SCALE = 4


def _local_mean_colour(rgb01: np.ndarray, weight: np.ndarray, sigma: float) -> tuple[np.ndarray, np.ndarray]:
    """Average colour of the pixels where weight is True, around every pixel.

    "Normalised convolution": blur(colour * weight) / blur(weight). Also returns blur(weight)
    (the share of such pixels nearby), so the caller can tell where there were almost none.
    All of it is done at 1/_COLOUR_SCALE size and only the results are scaled back up.
    """
    h, w = weight.shape
    size = (max(1, w // _COLOUR_SCALE), max(1, h // _COLOUR_SCALE))
    s = max(sigma / _COLOUR_SCALE, 0.5)
    wt = weight.astype(np.float32)
    w_small = cv2.GaussianBlur(cv2.resize(wt, size, interpolation=cv2.INTER_AREA), (0, 0), s)
    c_small = cv2.GaussianBlur(cv2.resize(rgb01 * wt[..., None], size, interpolation=cv2.INTER_AREA), (0, 0), s)
    mean_small = c_small / np.maximum(w_small, 1e-6)[..., None]
    up = (w, h)
    return (cv2.resize(mean_small, up, interpolation=cv2.INTER_LINEAR),
            cv2.resize(w_small, up, interpolation=cv2.INTER_LINEAR))


def close_mask(a: np.ndarray, radius: int) -> np.ndarray:
    """Morphological closing (dilate, then erode, disk of `radius`) with everything outside
    the array counted as BACKGROUND.

    OpenCV's default border counts the outside as foreground for the erosion, so a closing
    filled any strip of wall narrower than the disk between the person and the image edge
    (blocky wall "notches" kept as person beside a shoulder at the photo's side, dark_blue).
    Padding with zeros first fixes that, and removes nothing: a closing never lowers a pixel,
    and a body running off the photo's bottom edge keeps its rows (the dilation fills the
    padding next to it first)."""
    p = radius + 1
    padded = cv2.copyMakeBorder(a, p, p, p, p, cv2.BORDER_CONSTANT, value=0)
    closed = cv2.morphologyEx(padded, cv2.MORPH_CLOSE, _disk(radius))
    return closed[p:-p, p:-p]


def drop_unsure_far(out: np.ndarray, raw: np.ndarray, zone: np.ndarray, max_dist: float) -> np.ndarray:
    """Remove mask pixels inside `zone` that the model was unsure of AND that are far from
    anything it was sure of.

    Sure = RAW alpha >= HAIR_UNSURE_MAX_ALPHA. A pixel more than `max_dist` px from every sure
    pixel, with raw alpha below that, becomes background. The normal soft edge of the hair is
    a few px from the sure hair and stays; a flap of wall or a curtain edge the model
    half-kept beside the head (isnet on the real upload: raw alpha at most ~0.89, 40 px from
    the head) goes, whatever its shape."""
    sure = (raw >= config.HAIR_UNSURE_MAX_ALPHA).astype(np.uint8)
    if not sure.any():
        return out
    # distanceTransform: each pixel's distance to the nearest zero pixel, so invert `sure`.
    dist = cv2.distanceTransform(1 - sure, cv2.DIST_L2, 5)
    drop = zone & (dist > max_dist) & (raw < config.HAIR_UNSURE_MAX_ALPHA) & (out > 0)
    if not drop.any():
        return out
    res = out.copy()
    res[drop] = 0.0
    return res


def close_head_top(out: np.ndarray, guide: np.ndarray, top: np.ndarray, radius: int) -> np.ndarray:
    """Fill dents in the outline at the top of the head (`top`: above the eye line).

    The 0.5 outline is closed with a disk of `radius` (close_mask: the photo's edge counts as
    background) and softened by ~1 px like the rest of the edge; alpha is raised to it inside
    `top`, weighted by how far each pixel's colour is from the nearby wall (taken outside the
    closed outline): dark hair a little off the wall's colour fills in, a pixel of the wall
    itself does not (it would show as a blotch of wall). The shape, not the colour, says the
    hair goes on: where hair is nearly the wall's colour the model cuts a dent there."""
    binary = (out > config.MASK_THRESHOLD).astype(np.uint8)
    closed = close_mask(binary, radius)
    new = closed.astype(bool) & ~binary.astype(bool) & top
    if not new.any():
        return out
    img = guide.astype(np.float32) / 255.0
    wall_col, wall_w = _local_mean_colour(img, ~closed.astype(bool) & (out < 0.05), config.HALO_COLOUR_SIGMA_PX)
    lo, hi = config.HAIR_TOP_WALL_DIST_MIN, config.HAIR_TOP_WALL_DIST_FULL
    not_wall = np.clip((np.linalg.norm(img - wall_col, axis=2) - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
    not_wall[wall_w <= 0.01] = 0.0
    soft = cv2.GaussianBlur(closed.astype(np.float32), (0, 0), config.EDGE_FEATHER_SIGMA_PX) * not_wall
    res = out.copy()
    grow = cv2.dilate(new.astype(np.uint8), _disk(2)).astype(bool) & top
    res[grow] = np.maximum(res[grow], soft[grow])
    return res


def fill_hair_holes(out: np.ndarray, guide: np.ndarray, zone: np.ndarray, radius: int) -> np.ndarray:
    """Raise alpha of see-through pixels inside the hair outline whose colour is NOT the wall's.

    Inside = within the 0.5 outline with gaps up to `radius` px closed (close_mask). The wall
    colour comes from clear background OUTSIDE that outline (the hole itself may be skin).
    Weight: 0 below HAIR_HOLE_WALL_DIST_MIN from the wall colour, 1 from _FULL; alpha only
    goes up. A gap between strands shows the wall, so it stays see-through; the light skin of
    a parting the model called background (a white notch) becomes the person again."""
    sil = close_mask((out > config.MASK_THRESHOLD).astype(np.uint8), radius).astype(bool)
    holes = sil & zone & (out < 0.95)
    if not holes.any():
        return out
    img = guide.astype(np.float32) / 255.0
    wall_col, wall_w = _local_mean_colour(img, ~sil & (out < 0.05), config.HALO_COLOUR_SIGMA_PX)
    d = np.linalg.norm(img - wall_col, axis=2)
    lo, hi = config.HAIR_HOLE_WALL_DIST_MIN, config.HAIR_HOLE_WALL_DIST_FULL
    w = np.clip((d - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
    w[~holes | (wall_w <= 0.01)] = 0.0
    return np.maximum(out, w).astype(np.float32)


def refine_edge(
    alpha: np.ndarray, guide: np.ndarray, band: np.ndarray, protect: np.ndarray | None = None,
    fill_zone: np.ndarray | None = None,
) -> np.ndarray:
    """Sharpen the alpha edge using the photo itself; change pixels only inside `band`.

    1. Guided filter: inside every small window, alpha is re-fitted as a straight-line
       function of the photo's brightness (alpha ~ a*brightness + b). Where dark strands
       cross a light background, alpha follows the strands instead of the model's smooth
       blob. Brightness, not RGB: OpenCV's 3-channel version becomes numerically unstable
       when the colours in a window lie almost on one line (typical for hair over a wall)
       and then returns the blur unchanged (measured; see DECISIONS.md).
    2. Halo fix: a bright edge pixel whose colour lies near the local BACKGROUND colour (e.g.
       a ceiling light seen between hairs) gets a lower alpha. With B = nearby background
       colour and F = nearby person colour, a mixed pixel is I = alpha*F + (1-alpha)*B, so
       alpha = (I-B).(F-B) / |F-B|^2 (I projected onto the line from B to F). We only ever
       LOWER alpha with this, only for bright pixels (so dark hair is never thinned) and
       never inside `protect` (the face landmark hull: the face edge must stay intact).
    3. Hair colour matting: inside `fill_zone` (the hair zone), where the hair colour at the
       edge and the wall colour are clearly different, the projection (onto the line from the
       wall to the EDGE hair colour) decides the alpha of pixels the model was unsure about,
       up or down; pixels it was sure about can only go up. Black hair on a navy wall has the
       wall's brightness, so step 1 cannot see that edge and left alpha ~0.5 (a light grey band
       on white at the parting, dark_blue); the hue tells them apart.

    alpha: float32 H x W 0-1. guide: RGB uint8 H x W x 3 (the photo crop). Returns float32 0-1.
    """
    out = alpha.astype(np.float32).copy()
    sigma = config.HALO_COLOUR_SIGMA_PX
    box = _band_slices(band, config.GUIDED_RADIUS_PX + int(3 * sigma))
    if box is None:
        return out
    a = out[box]             # a view: writing into it writes into out
    a0 = a.copy()            # the input alpha, for the colour estimates below
    b = band[box]
    img = guide[box].astype(np.float32) / 255.0
    luma = _luma(img)

    r, eps = config.GUIDED_RADIUS_PX, config.GUIDED_EPS
    gf = cv2.ximgproc.guidedFilter(luma, a0, r, eps)
    # Trust the guided result only where the photo actually shows an edge. Where hair and
    # background are equally bright (e.g. a wall in shadow) the photo has nothing to follow
    # and the filter would only blur the edge outwards. Weight = var / (var + eps): ~1 where
    # the brightness varies a lot in the window, ~0 where it is flat (same rule the guided
    # filter itself uses to decide how much to follow the photo).
    k = (2 * r + 1, 2 * r + 1)
    mean = cv2.boxFilter(luma, -1, k)
    var = np.maximum(cv2.boxFilter(luma * luma, -1, k) - mean * mean, 0.0)
    w = var / (var + eps)
    # Where the photo is flat (hair and wall the same grey), the model's wide soft ramp is
    # only its uncertainty, not real see-through hair: shown on white it is a grey rim
    # ending in a hard step at the solid interior. There we steepen the ramp around its 0.5
    # line (slope x HAIR_FLAT_SHARPEN), which keeps the outline where the model put it but
    # makes it a narrow edge. Where the photo does show an edge, the guided filter decides.
    k_sharp = config.HAIR_FLAT_SHARPEN
    flat = np.clip(0.5 + (a0 - 0.5) * k_sharp, 0.0, 1.0)
    a[b] = np.clip(w[b] * gf[b] + (1.0 - w[b]) * flat[b], 0.0, 1.0)

    # B from clearly-background pixels. F only from pixels well INSIDE the person (alpha
    # > 0.95 and eroded by the band width): the model sometimes labels a strip of wall
    # next to the hair as person, and those pixels must not count as "person colour".
    b_col, b_w = _local_mean_colour(img, a0 < 0.05, sigma)
    inner = cv2.erode((a0 > 0.95).astype(np.uint8), _disk(config.EDGE_BAND_PX)).astype(bool)
    f_col, f_w = _local_mean_colour(img, inner, sigma)

    # How strongly the halo fix applies, the larger of two soft ramps (soft, not a hard cut,
    # so pixels just either side of a threshold are treated alike; a hard cut leaves
    # salt-and-pepper holes in an off-white wall):
    # - brightness: 0 below HALO_MIN_LUMA, 1 from HALO_FULL_LUMA (a light wall or lamp);
    # - contrast: 0 below HALO_MIN_CONTRAST, 1 from HALO_FULL_CONTRAST, the colour distance
    #   between the nearby person and nearby background. This catches a MID-GREY wall behind
    #   dark hair (the grey ring at the hair top), which the brightness ramp never reached.
    #   Where person and wall look alike the projection below is unreliable, so it stays off.
    lo, hi = config.HALO_MIN_LUMA, config.HALO_FULL_LUMA
    gate = np.clip((luma - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
    contrast = np.linalg.norm(f_col - b_col, axis=2)
    clo, chi = config.HALO_MIN_CONTRAST, config.HALO_FULL_CONTRAST
    gate = np.maximum(gate, np.clip((contrast - clo) / max(chi - clo, 1e-6), 0.0, 1.0))
    gate[~b] = 0.0
    if protect is not None:
        gate[protect[box]] = 0.0
    if gate.any():
        # From here on only the gated pixels (a few % of the box) are computed.
        idx = np.nonzero(gate)
        bc, fc, px, g = b_col[idx], f_col[idx], img[idx], gate[idx]
        d = fc - bc
        d2 = (d * d).sum(axis=1)
        proj = np.clip(((px - bc) * d).sum(axis=1) / np.maximum(d2, 1e-6), 0.0, 1.0)
        # Trust the projection only where both colours were seen nearby (at least 1 % of the
        # window) and differ enough to tell apart (colour distance > 0.1 on the 0-1 scale).
        g[(b_w[idx] <= 0.01) | (f_w[idx] <= 0.01) | (d2 <= 0.01)] = 0.0
        # Move alpha towards the projection by `gate`, and only ever downwards.
        cur = a[idx]
        a[idx] = cur - g * (cur - np.minimum(cur, proj))

    if fill_zone is not None:
        # Hair colour right at the edge: a thin ring of solid pixels just inside the outline.
        solid = (a0 > 0.95).astype(np.uint8)
        ring = inner & ~cv2.erode(solid, _disk(config.HAIR_FILL_RING_PX)).astype(bool)
        h_col, h_w = _local_mean_colour(img, ring, config.HAIR_FILL_SIGMA_PX)
        lo2, hi2 = config.HAIR_FILL_MIN_CONTRAST, config.HAIR_FILL_FULL_CONTRAST
        fill = np.clip((np.linalg.norm(h_col - b_col, axis=2) - lo2) / max(hi2 - lo2, 1e-6), 0.0, 1.0)
        fill[~(b & fill_zone[box])] = 0.0
        if fill.any():
            idx = np.nonzero(fill)
            bc, fc, px, g = b_col[idx], h_col[idx], img[idx], fill[idx]
            d = fc - bc
            d2 = (d * d).sum(axis=1)
            t = ((px - bc) * d).sum(axis=1) / np.maximum(d2, 1e-6)
            # Distance from the wall-to-hair colour line: a third colour (parting skin) is not
            # a mix of the two, and its projection means nothing.
            off = np.linalg.norm((px - bc) - t[:, None] * d, axis=1)
            proj = np.clip(t, 0.0, 1.0)
            # Both colours seen nearby, and far enough apart (distance > 0.08) to tell apart.
            g[(b_w[idx] <= 0.01) | (h_w[idx] <= 0.01) | (d2 <= 0.0064)
              | (off > config.HAIR_FILL_MAX_OFF_LINE)] = 0.0
            # Where the model was unsure (input alpha < UNCERTAIN_HIGH) the colour decides, up
            # or down: a half-transparent strip of wall-coloured pixels above dark hair goes to
            # wall instead of showing as a grey band on white. Where the model was sure, colour
            # may only add: dark strands inside the hair can project low, and must not become holes.
            cur = a[idx]
            target = np.where(a0[idx] < config.UNCERTAIN_HIGH, proj, np.maximum(cur, proj))
            a[idx] = cur + g * (target - cur)
    return out


def clean_mask(
    alpha: np.ndarray, face_mask: np.ndarray, guide: np.ndarray | None = None, zones: Zones | None = None
) -> tuple[np.ndarray, CleanStats]:
    """Keep only the person whose face is in face_mask; fill holes; refine and soften the edge;
    make the interior fully opaque.

    alpha, face_mask (and guide, the RGB photo crop) are the same size. guide=None skips the
    photo-based edge refinement (used by the model-free tests). zones (see zones()) turns on
    the hair-hole closing and shoulder smoothing; None = the same edge treatment everywhere.
    Returns new alpha + stats.
    """
    binary = alpha > config.MASK_THRESHOLD
    total_fg = int(binary.sum())

    # a) Keep the connected region that overlaps the face most. Other people, a chair
    #    back, a poster etc. are separate regions and are dropped.
    n, labels = cv2.connectedComponents(binary.astype(np.uint8), connectivity=8)
    if n > 1:
        overlap = np.bincount(labels[face_mask], minlength=n)
        overlap[0] = 0  # label 0 = background
        if overlap.max() > 0:
            keep_label = int(overlap.argmax())
        else:  # face not segmented at all: fall back to the largest region (flags will show it)
            keep_label = int(np.bincount(labels.ravel(), minlength=n)[1:].argmax()) + 1
        keep = labels == keep_label
    else:
        keep = binary
    removed_frac = (total_fg - int(keep.sum())) / total_fg if total_fg else 0.0

    # b) Fill holes: background regions that do NOT touch the array border are enclosed
    #    by the person. Fill small ones, and faint ones of any size (mean alpha clearly above
    #    0: a semi-transparent patch on the neck or chest). A big enclosed gap with alpha ~0
    #    (arm on hip) is real background and stays.
    max_hole = config.HOLE_MAX_AREA_FRAC * max(int(face_mask.sum()), 1)
    n_bg, bg_labels, stats, _ = cv2.connectedComponentsWithStats((~keep).astype(np.uint8), connectivity=4)
    border = np.unique(np.concatenate([bg_labels[0], bg_labels[-1], bg_labels[:, 0], bg_labels[:, -1]]))
    area = stats[:, cv2.CC_STAT_AREA]
    mean_alpha = np.bincount(bg_labels.ravel(), weights=alpha.ravel(), minlength=n_bg) / np.maximum(area, 1)
    fill = np.zeros(n_bg, bool)
    fill[1:] = (area[1:] < max_hole) | (mean_alpha[1:] >= config.SEMI_HOLE_MIN_MEAN_ALPHA)
    fill[border] = False
    holes = fill[bg_labels]

    # c) New alpha: the model's soft values near the kept region (grown a few px so the
    #    semi-transparent hair edge just outside the 0.5 line is not chopped off), 1 in filled
    #    holes, 0 everywhere else.
    near_keep = cv2.dilate(keep.astype(np.uint8), _disk(config.KEEP_DILATE_PX)).astype(bool)
    out = np.where(near_keep, alpha, 0.0).astype(np.float32)
    out[holes] = 1.0

    # Uncertainty is measured before feathering, so it reflects the model, not our blur.
    person = keep | holes
    band = edge_band(person, config.EDGE_BAND_PX)
    in_band = out[band]
    uncertain = ((in_band > config.UNCERTAIN_LOW) & (in_band < config.UNCERTAIN_HIGH)).mean() if in_band.size else 0.0

    # c2) Hair zone: close see-through pockets ("grey patches" at the hair top). A grey-level
    #     closing (dilate, then erode, with a small disk) only ever RAISES alpha: pockets and
    #     notches narrower than the disk fill up, while the outer edge and any strand sticking
    #     out keep their values (closing never lowers a pixel).
    scale = model_px(out.shape)
    if zones is not None:
        r = max(1, round(config.HAIR_CLOSE_MODEL_PX * scale))
        closed = close_mask(out, r)
        out = np.where(zones.hair, np.maximum(out, closed), out).astype(np.float32)

    # d) Soften: a ~1 px Gaussian removes stair-steps from the upscaled mask.
    out = cv2.GaussianBlur(out, (0, 0), config.EDGE_FEATHER_SIGMA_PX)
    # e) Refine the edge band against the photo (hair strands back, bright halos out). Not on
    #    the shoulders: clothes have no strands, and there the per-pixel halo rule only
    #    notched the outline (ragged shoulders, part 15 diagnosis).
    if guide is not None:
        hair_band = band if zones is None else band & (zones.shoulder < 0.5)
        out = refine_edge(out, guide, hair_band, protect=face_mask,
                          fill_zone=None if zones is None else zones.hair)
    # e1) Hair zone: drop what the model was unsure of far from what it was sure of
    #     (drop_unsure_far), and
    #     fill see-through pixels inside the hair that are not the wall's colour (fill_hair_holes).
    if zones is not None:
        if zones.face_w > 0:
            out = drop_unsure_far(out, alpha, zones.hair, config.HAIR_UNSURE_MAX_DIST_FACE * zones.face_w)
        if guide is not None:
            out = fill_hair_holes(out, guide, zones.hair & ~face_mask,
                                  max(1, round(config.HAIR_HOLE_CLOSE_MODEL_PX * scale)))
        if guide is not None and zones.top is not None and zones.face_w > 0:
            out = close_head_top(out, guide, zones.top, max(1, round(config.HAIR_TOP_CLOSE_FACE * zones.face_w)))
    # e2) Shoulder zone: a smooth outline. Close small notches in the 0.5 outline, blur it,
    #     then turn the blur back into a narrow soft edge: with a Gaussian of sigma s, the
    #     blurred step rises by 1/(s*sqrt(2*pi)) per px at the outline, so multiplying by
    #     s*sqrt(2*pi)/edge_px makes the 0-to-1 transition about edge_px wide. Blended in by
    #     the zone weight, so there is no seam at the zone's top.
    if zones is not None and zones.shoulder.any():
        b = close_mask((out > config.MASK_THRESHOLD).astype(np.uint8),
                       max(1, round(config.SHOULDER_CLOSE_MODEL_PX * scale)))
        s = config.SHOULDER_SMOOTH_MODEL_PX * scale
        blurred = cv2.GaussianBlur(b.astype(np.float32), (0, 0), s)
        k = s * np.sqrt(2 * np.pi) / max(config.SHOULDER_EDGE_MODEL_PX * scale, 1.0)
        smooth = np.clip(0.5 + (blurred - 0.5) * k, 0.0, 1.0)
        out = (zones.shoulder * smooth + (1.0 - zones.shoulder) * out).astype(np.float32)
    # f) Solid interior: every pixel more than INTERIOR_SOLID_PX inside the outline is fully
    #    the person. distanceTransform gives each person pixel its distance to the nearest
    #    background pixel. The outline is taken from the alpha as it is NOW (after refinement
    #    may have moved it a few px), i.e. the outline the customer sees. Filled holes are
    #    already 1, so faint patches inside the body count as inside.
    dist = cv2.distanceTransform((out > config.MASK_THRESHOLD).astype(np.uint8), cv2.DIST_L2, 5)
    out[dist > config.INTERIOR_SOLID_PX] = 1.0
    # g) Zero the tiny values the blur spreads outwards, so the background stays exactly
    #    the new colour.
    out[out < 1 / 512] = 0.0
    return np.clip(out, 0.0, 1.0), CleanStats(float(removed_frac), int(holes.sum()), float(uncertain))


# ------------------------------------------------------- full pipeline


def remove_background(image: np.ndarray, face_result: FaceMeasurement, model: str | None = None,
                      studio: bool = False) -> BackgroundResult:
    """Return the person's alpha mask (float 0-1, full image size), quality flags and timings.
    studio: the larger box of the studio portrait (head_crop_box)."""
    if face_result.face is None:
        raise ValueError("remove_background needs a detected face (face_result.face is None)")
    model = model or config.BG_MODEL
    face = face_result.face
    h, w = image.shape[:2]
    timing: dict[str, float] = {}

    t = time.perf_counter()
    box = head_crop_box(face, w, h, studio)
    ys, xs = _slices(box)
    crop = image[ys, xs]
    timing["crop"] = _ms(t)

    crop_alpha, t_pred = predict_alpha(crop, model)
    timing["crop"] += t_pred["preprocess"]  # resize + pad + normalise belong to the crop step
    timing["model"] = t_pred["model"]
    timing["upscale"] = t_pred["upscale"]

    t = time.perf_counter()
    z = zones(face, crop_alpha.shape, offset=(int(box.x), int(box.y)))
    face_mask = z.face
    crop_alpha, stats = clean_mask(crop_alpha, face_mask, guide=crop, zones=z)
    alpha = np.zeros((h, w), np.float32)
    alpha[ys, xs] = crop_alpha  # everything outside the crop is background

    fg = crop_alpha > config.MASK_THRESHOLD
    face_fg_frac = float(fg[face_mask].mean()) if face_mask.any() else 0.0
    flags = BackgroundFlags(
        uncertain_edge_frac=stats.uncertain_edge_frac,
        removed_blob_frac=stats.removed_blob_frac,
        touches_top=bool((alpha[0] > config.MASK_THRESHOLD).any()),
        touches_crop_top=bool(box.y > 0 and fg[0].any()),
        face_fg_frac=face_fg_frac,
        face_fully_foreground=face_fg_frac >= config.FACE_FG_MIN_FRAC,
        holes_filled_px=stats.holes_filled_px,
    )
    timing["cleanup"] = _ms(t)
    return BackgroundResult(alpha=alpha, crop_box=box, flags=flags, timing_ms=timing, model=model)


# ---------------------------------------------------- 4. colour spill fix


_fg_warm = False
_fg_lock = threading.Lock()


def warm_up_foreground() -> None:
    """Load pymatting once, ahead of the first photo.

    Importing pymatting takes ~3-4 s on a laptop: numba loads its compiled functions from
    pymatting's on-disk cache (they are declared with cache=True, so nothing is recompiled;
    measured: the 1st and 2nd call take the same time). Doing it when the models load moves
    that one-off cost out of the first customer's request. A tiny run also starts numba's
    thread pool.
    """
    global _fg_warm
    if _fg_warm:
        return
    with _fg_lock:
        if not _fg_warm:
            from pymatting import estimate_foreground_ml

            a = np.zeros((16, 16), np.float32)
            a[:, 8:] = 1.0
            estimate_foreground_ml(np.zeros((16, 16, 3), np.float32), a)
            _fg_warm = True


def colour_band(alpha: np.ndarray) -> np.ndarray:
    """The pixels whose colour estimate_foreground may change (and edge_quality scores):
    within EDGE_BAND_PX of the 0.5 outline, plus every partly transparent pixel."""
    return edge_band(alpha > config.MASK_THRESHOLD, config.EDGE_BAND_PX) | ((alpha > 0) & (alpha < 1))


def person_luma_limit(rgb01: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Per pixel: the brightness (0-1) of the BRIGHTEST solid person pixel within
    PERSON_LUMA_RADIUS_PX; 0 where none is that close.

    Solid = alpha > 0.95 and at least EDGE_BAND_PX inside the outline (edge pixels may still
    be mixed with the wall). The maximum, not the average: next to a white collar and dark
    hair, an edge pixel as light as the collar is fine; only lighter than everything near
    it (and than the new background) is a halo. Grey dilation = maximum over a disk.
    """
    inner = cv2.erode((alpha > 0.95).astype(np.uint8), _disk(config.EDGE_BAND_PX)).astype(bool)
    luma = np.where(inner, _luma(rgb01), 0.0).astype(np.float32)
    return cv2.dilate(luma, _disk(config.PERSON_LUMA_RADIUS_PX))


def decontaminate(rgb01: np.ndarray, fg: np.ndarray, alpha: np.ndarray, zones: Zones) -> None:
    """Remove what is left of the old background from the edge colours, in place.

    rgb01: the original crop (0-1); fg: estimate_foreground's colours for the same crop
    (modified); alpha: the crop's final alpha.
    1. Recolour old wall kept as hair: in the hair zone (never the face), a pixel whose
       ORIGINAL colour is close to the nearby background and far from the nearby person
       colour is a piece of wall the mask kept (a grey patch at the hair top). Its colour
       becomes the local hair colour.
    2. Brightness cap in the edge band: no colour may be brighter than the brightest solid
       person pixel nearby (+ FG_LUMA_TOL). The result is alpha*fg + (1-alpha)*new_bg, a mix
       of two colours that are both no brighter than max(person, new background), so no
       edge pixel can come out lighter than both: no halo, by construction. Only the
       brightness is scaled down (the hue stays).
    """
    sigma = config.HALO_COLOUR_SIGMA_PX
    inner = cv2.erode((alpha > 0.95).astype(np.uint8), _disk(config.EDGE_BAND_PX)).astype(bool)
    f_col, f_w = _local_mean_colour(rgb01, inner, sigma)
    b_col, b_w = _local_mean_colour(rgb01, alpha < 0.05, sigma)
    d_bg = np.linalg.norm(rgb01 - b_col, axis=2)
    d_fg = np.linalg.norm(rgb01 - f_col, axis=2)
    wall = (zones.hair & ~zones.face & (alpha > 0) & (b_w > 0.01) & (f_w > 0.01)
            & (d_bg < config.WALL_BG_DIST) & (d_fg > config.WALL_FG_DIST))
    fg[wall] = f_col[wall]

    band = colour_band(alpha) & ~zones.face
    limit = person_luma_limit(rgb01, alpha) + config.FG_LUMA_TOL
    luma = _luma(fg)
    over = band & (limit > config.FG_LUMA_TOL) & (luma > limit)   # only where a person pixel was seen
    fg[over] *= (limit[over] / np.maximum(luma[over], 1e-6))[:, None]


def estimate_foreground(image: np.ndarray, alpha: np.ndarray, crop_box: Box | None = None,
                        face: FaceData | None = None) -> np.ndarray:
    """True foreground colours (float32 H x W x 3, 0-1), fixed only along the edge.

    With `face`, also decontaminate() the crop (old wall in the hair recoloured, edge
    brightness capped).

    At a soft edge a pixel is a mix: pixel = alpha*person + (1-alpha)*old_background.
    Blending that pixel onto white leaves a tint of the old background (a "halo").
    pymatting estimates the unmixed person colour. It is only needed where alpha is
    between 0 and 1, so we run it on the bounding box of the edge band (plus FG_PAD_PX of
    context), shrunk to at most FG_MAX_SIDE px, and copy its result only into the band;
    skin and clothes elsewhere keep their exact original pixels. Only the colour estimate
    is shrunk: alpha keeps full resolution, so edge sharpness is unchanged.
    """
    from pymatting import estimate_foreground_ml

    fg = image.astype(np.float32) / 255.0
    h, w = alpha.shape
    box = crop_box or Box(0, 0, w, h)
    ys, xs = _slices(box)
    a = alpha[ys, xs]
    band = colour_band(a)
    sub = _band_slices(band, config.FG_PAD_PX)
    if sub is None:
        return fg
    region = fg[ys, xs][sub]  # a view into fg: writing into it writes into fg
    a_sub, b_sub = a[sub], band[sub]

    sh, sw = a_sub.shape
    scale = min(1.0, config.FG_MAX_SIDE / max(sh, sw))
    if scale < 1.0:
        size = (max(1, round(sw * scale)), max(1, round(sh * scale)))
        est = estimate_foreground_ml(cv2.resize(region, size, interpolation=cv2.INTER_AREA),
                                     cv2.resize(a_sub, size, interpolation=cv2.INTER_AREA))
        est = cv2.resize(est.astype(np.float32), (sw, sh), interpolation=cv2.INTER_LINEAR)
    else:
        # pymatting works in float32 internally, so pass float32 (no float64 copy).
        est = estimate_foreground_ml(region, a_sub.astype(np.float32))
    region[b_sub] = np.clip(est[b_sub], 0.0, 1.0)
    if face is not None:
        crop_rgb = image[ys, xs].astype(np.float32) / 255.0
        z = zones(face, a.shape, offset=(int(box.x), int(box.y)))
        decontaminate(crop_rgb, fg[ys, xs], a, z)   # fg[ys, xs] is a view: changed in place
    return fg


# --------------------------------------------------------- 5. composite

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def parse_hex(bg_hex: str) -> tuple[int, int, int]:
    m = _HEX.match(bg_hex.strip())
    if not m:
        raise ValueError(f"background colour must look like #RRGGBB, got {bg_hex!r}")
    v = m.group(1)
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def composite(image: np.ndarray, alpha: np.ndarray, foreground: np.ndarray | None, bg_hex: str) -> np.ndarray:
    """Blend onto a solid colour: out = fg*alpha + bg*(1-alpha), as uint8 RGB.

    foreground: from estimate_foreground (0-1 floats); None = use the original pixels.
    Where alpha is exactly 0 the result is exactly the background colour.
    """
    bg = np.array(parse_hex(bg_hex), np.float32)
    fg = image.astype(np.float32) if foreground is None else foreground.astype(np.float32) * 255.0
    a = alpha.astype(np.float32)[..., None]
    out = fg * a + bg * (1.0 - a)
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)
