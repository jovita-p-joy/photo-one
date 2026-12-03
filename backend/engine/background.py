"""Background removal: cut the person out and put them on a solid colour.

Pipeline (each step is a function below, so it can be tested and timed alone):
1. head_crop_box   - a head-and-shoulders crop around the face found by measure_face.
2. predict_alpha   - run the segmentation model (BiRefNet / IS-Net, ONNX) on that crop
                     at 1024 px, then upscale only the mask back to crop size.
3. clean_mask      - keep only the region containing the face, fill small holes,
                     soften the edge.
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

            _sessions[model] = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    return _sessions[model]


def release_bg_session(model: str | None = None) -> None:
    """Drop a cached session to free its memory (BiRefNet needs several GB). For tools
    such as the benchmark that load one model after another; the API never calls this."""
    with _session_lock:
        _sessions.pop(model or config.BG_MODEL, None)


def bg_model_available(model: str | None = None) -> bool:
    return config.BG_MODELS[model or config.BG_MODEL]["file"].exists()


# ---------------------------------------------------------------- 1. crop


def head_crop_box(face: FaceData, width: int, height: int) -> Box:
    """Head-and-shoulders box around the face, clamped to the image, in whole pixels."""
    b = face.box
    x0 = b.x - config.CROP_SIDE_FACTOR * b.width
    x1 = b.x + b.width + config.CROP_SIDE_FACTOR * b.width
    y0 = b.y - config.CROP_TOP_FACTOR * b.height
    y1 = b.y + b.height + config.CROP_BOTTOM_FACTOR * b.height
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


def clean_mask(alpha: np.ndarray, face_mask: np.ndarray) -> tuple[np.ndarray, CleanStats]:
    """Keep only the person whose face is in face_mask; fill small holes; soften the edge.

    alpha and face_mask are the same size (we pass the crop). Returns new alpha + stats.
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
    #    by the person. Fill only small ones; a big enclosed gap (arm on hip) is real background.
    max_hole = config.HOLE_MAX_AREA_FRAC * max(int(face_mask.sum()), 1)
    n_bg, bg_labels, stats, _ = cv2.connectedComponentsWithStats((~keep).astype(np.uint8), connectivity=4)
    border = np.unique(np.concatenate([bg_labels[0], bg_labels[-1], bg_labels[:, 0], bg_labels[:, -1]]))
    small = np.zeros(n_bg, bool)
    small[1:] = stats[1:, cv2.CC_STAT_AREA] < max_hole
    small[border] = False
    holes = small[bg_labels]

    # c) New alpha: the model's soft values near the kept region (grown a few px so the
    #    semi-transparent hair edge just outside the 0.5 line is not chopped off), 1 in filled
    #    holes, 0 everywhere else.
    near_keep = cv2.dilate(keep.astype(np.uint8), _disk(config.KEEP_DILATE_PX)).astype(bool)
    out = np.where(near_keep, alpha, 0.0).astype(np.float32)
    out[holes] = 1.0

    # Uncertainty is measured before feathering, so it reflects the model, not our blur.
    band = edge_band(keep | holes, config.EDGE_BAND_PX)
    in_band = out[band]
    uncertain = ((in_band > config.UNCERTAIN_LOW) & (in_band < config.UNCERTAIN_HIGH)).mean() if in_band.size else 0.0

    # d) Soften: a ~1 px Gaussian removes stair-steps from the upscaled mask. Then zero the
    #    tiny values the blur spreads outwards, so the background stays exactly the new colour.
    out = cv2.GaussianBlur(out, (0, 0), config.EDGE_FEATHER_SIGMA_PX)
    out[out < 1 / 512] = 0.0
    return np.clip(out, 0.0, 1.0), CleanStats(float(removed_frac), int(holes.sum()), float(uncertain))


# ------------------------------------------------------- full pipeline


def remove_background(image: np.ndarray, face_result: FaceMeasurement, model: str | None = None) -> BackgroundResult:
    """Return the person's alpha mask (float 0-1, full image size), quality flags and timings."""
    if face_result.face is None:
        raise ValueError("remove_background needs a detected face (face_result.face is None)")
    model = model or config.BG_MODEL
    face = face_result.face
    h, w = image.shape[:2]
    timing: dict[str, float] = {}

    t = time.perf_counter()
    box = head_crop_box(face, w, h)
    ys, xs = _slices(box)
    crop = image[ys, xs]
    timing["crop"] = _ms(t)

    crop_alpha, t_pred = predict_alpha(crop, model)
    timing["crop"] += t_pred["preprocess"]  # resize + pad + normalise belong to the crop step
    timing["model"] = t_pred["model"]
    timing["upscale"] = t_pred["upscale"]

    t = time.perf_counter()
    face_mask = face_hull_mask(face, crop_alpha.shape, offset=(int(box.x), int(box.y)))
    crop_alpha, stats = clean_mask(crop_alpha, face_mask)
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


def estimate_foreground(image: np.ndarray, alpha: np.ndarray, crop_box: Box | None = None) -> np.ndarray:
    """True foreground colours (float32 H x W x 3, 0-1), fixed only along the edge.

    At a soft edge a pixel is a mix: pixel = alpha*person + (1-alpha)*old_background.
    Blending that pixel onto white leaves a tint of the old background (a "halo").
    pymatting estimates the unmixed person colour. It is only needed where alpha is
    between 0 and 1, so we run it on the crop and copy its result only into the edge
    band; skin and clothes elsewhere keep their exact original pixels.
    """
    from pymatting import estimate_foreground_ml

    fg = image.astype(np.float32) / 255.0
    h, w = alpha.shape
    box = crop_box or Box(0, 0, w, h)
    ys, xs = _slices(box)
    a = alpha[ys, xs]
    band = edge_band(a > config.MASK_THRESHOLD, config.EDGE_BAND_PX) | ((a > 0) & (a < 1))
    if not band.any():
        return fg
    est = estimate_foreground_ml(fg[ys, xs].astype(np.float64), a.astype(np.float64))
    region = fg[ys, xs]  # a view: writing into it writes into fg
    region[band] = np.clip(est[band], 0.0, 1.0)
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
