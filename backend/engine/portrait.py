"""Demo studio portrait (STUDIO_DEMO): a retouched head-and-chest portrait on a studio wall.

NOT for official documents. Built from a normal laptop / phone photo in these steps (each
timed in the report):

  crop      the studio crop (crop.compute_crop with studio_document: head 40-45 %, small
            space above the hair, mid-chest, 3:4), cut at source resolution
  upscale   Real-ESRGAN x2 on the head when the output is much bigger than the source crop
  resize    to the output size (Lanczos)
  segment   MediaPipe multiclass selfie segmenter: hair / face skin / body skin masks
  restore   GFPGAN v1.4 on the aligned face, blended; its tone replaced by the photo's own
  hair      neat hair silhouette, no flyaways (studio.neat_hair), edge colours from inside
  retouch   frequency-separation skin smoothing; cast fix; curves; face shadows lifted; soft
            portrait light; black point; CLAHE local contrast; vibrance; eye whites, teeth
  look      a 3D colour LUT (natural / bright / warm), on the person only
  backdrop  a generated studio wall (radial gradient, vignette, noise), soft shoulder shadow,
            light wrap on the outer edge, the photo's grain on the wall, then sharpening

prepare_portrait() does everything up to the look (the slow part); finish_portrait() adds the
look and the wall, so scripts/studio_lab.py can show the three looks from one preparation.
Models live in STUDIO_MODELS_DIR (scripts/download_models.py --studio). Without GFPGAN or
Real-ESRGAN those steps are skipped (the report says so); without the segmenter, skin comes
from colour (studio.skin_mask). All numbers: STUDIO_* in engine/config.py.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace

import cv2
import numpy as np

from engine import config
from engine.background import face_hull_mask
from engine.crop import CropPlan, apply_crop
from engine.face import Box, FaceData, KeyPoints, Point
from engine.finish import noise_sigma
from engine.studio import (LIPS, _feather, _guided_self, _norm_blur, _poly, _pts, black_point,
                           cast_shift, feature_mask, neat_hair, sclera_mask,
                           skin_mask)

# Inner lip line (MediaPipe face mesh): the open mouth, where teeth show.
INNER_LIPS = [78, 95, 88, 178, 87, 14, 317, 402, 318, 324, 308, 415, 310, 311, 312, 13, 82, 81, 80, 191]
# GFPGAN's 512 x 512 face template (FFHQ alignment, as facexlib uses for GFPGAN): image-left
# eye, image-right eye, nose tip, image-left and image-right mouth corner.
FFHQ_512 = np.array([[192.98138, 239.94708], [318.90277, 240.1936], [256.63416, 314.01935],
                     [201.26117, 371.41043], [313.08905, 371.15118]], np.float32)
# The same five points on the MediaPipe mesh: iris centres (468 = subject's right = image
# left), nose tip, mouth corners.
MESH_5 = [468, 473, 1, 61, 291]
# Multiclass segmenter's classes (confidence masks, in this order).
SEG_CLASSES = ("background", "hair", "body_skin", "face_skin", "clothes", "others")


# ------------------------------------------------------------------ models


_lock = threading.Lock()
_sessions: dict[str, object] = {}


def model_path(name: str):
    return config.STUDIO_MODELS_DIR / name


def _onnx(name: str):
    """A cached onnxruntime CPU session, or None when the model file is missing."""
    with _lock:
        if name not in _sessions:
            path = model_path(name)
            if not path.exists():
                _sessions[name] = None
            else:
                import onnxruntime as ort

                _sessions[name] = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        return _sessions[name]


def _segmenter():
    with _lock:
        if "segmenter" not in _sessions:
            path = model_path("selfie_multiclass_256x256.tflite")
            if not path.exists():
                _sessions["segmenter"] = None
            else:
                from mediapipe.tasks.python import BaseOptions, vision

                opts = vision.ImageSegmenterOptions(base_options=BaseOptions(model_asset_path=str(path)),
                                                    output_confidence_masks=True, output_category_mask=False)
                _sessions["segmenter"] = vision.ImageSegmenter.create_from_options(opts)
        return _sessions["segmenter"]


def models_available() -> dict[str, bool]:
    return {n: model_path(n).exists() for n in
            ("gfpgan_1.4.onnx", "real_esrgan_x2.onnx", "selfie_multiclass_256x256.tflite")}


# ------------------------------------------------------------------ geometry


def plan_matrix(plan: CropPlan, out_size: tuple[int, int]) -> np.ndarray:
    """2x3 affine matrix: source photo px -> output px (the plan's rotation, box, scale)."""
    x0, y0, x1, y1 = plan.box
    if plan.angle_deg:
        m = cv2.getRotationMatrix2D(plan.center, plan.angle_deg, 1.0)
    else:
        m = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    m = m.copy()
    m[0, 2] -= x0
    m[1, 2] -= y0
    sx, sy = out_size[0] / (x1 - x0), out_size[1] / (y1 - y0)
    return np.array([m[0] * sx, m[1] * sy])


def face_in_output(face: FaceData, m: np.ndarray) -> FaceData:
    """The face's landmarks, key points and box mapped through `m` (pose unchanged)."""
    lm = np.array(face.landmarks, np.float64)
    xy = lm[:, :2] @ m[:, :2].T + m[:, 2]
    scale = float(np.sqrt(abs(np.linalg.det(m[:, :2]))))
    landmarks = [(float(x), float(y), float(z) * scale) for (x, y), z in zip(xy, lm[:, 2])]

    def pt(p: Point) -> Point:
        q = m[:, :2] @ np.array([p.x, p.y]) + m[:, 2]
        return Point(float(q[0]), float(q[1]))

    kp = face.key_points
    key = KeyPoints(**{k: pt(getattr(kp, k)) for k in kp.__dataclass_fields__})
    b = face.box
    corners = np.array([[b.x, b.y], [b.x + b.width, b.y], [b.x, b.y + b.height], [b.x + b.width, b.y + b.height]])
    c = corners @ m[:, :2].T + m[:, 2]
    box = Box(float(c[:, 0].min()), float(c[:, 1].min()), float(np.ptp(c[:, 0])), float(np.ptp(c[:, 1])))
    return replace(face, box=box, key_points=key, landmarks=landmarks)


def cut_out(arr: np.ndarray, plan: CropPlan, out_size: tuple[int, int], interp: int) -> np.ndarray:
    """`arr` (source size) mapped straight to the output size through the plan: one warp,
    no intermediate resize. Where the crop reaches past the photo's sides or bottom, the
    photo's edge pixels continue (the shirt goes on to the frame's edge instead of stopping
    in a hard line); see above_photo for the top."""
    return cv2.warpAffine(arr, plan_matrix(plan, out_size), out_size, flags=interp,
                          borderMode=cv2.BORDER_REPLICATE)


def above_photo(plan: CropPlan, out_size: tuple[int, int], src_h: int, src_w: int) -> np.ndarray:
    """Output pixels that lie above the photo's top edge (bool). Nothing is continued there:
    repeated hair would look like streaks; it is studio wall."""
    inv = cv2.invertAffineTransform(plan_matrix(plan, out_size))
    w, h = out_size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    src_y = inv[1, 0] * xx + inv[1, 1] * yy + inv[1, 2]
    return src_y < 0


# ------------------------------------------------------------------ upscale


def esrgan(rgb01: np.ndarray) -> np.ndarray | None:
    """Real-ESRGAN x2 (RGB 0-1 float -> twice the size), or None without the model."""
    s = _onnx("real_esrgan_x2.onnx")
    if s is None:
        return None
    # The x2 model starts with a pixel-unshuffle: both sides must be even (reflect-pad, crop after).
    h, w = rgb01.shape[:2]
    padded = np.pad(rgb01, ((0, h % 2), (0, w % 2), (0, 0)), mode="reflect")
    x = np.ascontiguousarray(padded.transpose(2, 0, 1)[None], np.float32)
    y = s.run(None, {s.get_inputs()[0].name: x})[0][0]
    return np.clip(y.transpose(1, 2, 0)[:2 * h, :2 * w], 0.0, 1.0).astype(np.float32)


def upscaled_head(src01: np.ndarray, plan: CropPlan, out_size: tuple[int, int], face: FaceData,
                  base: np.ndarray, rep: dict) -> np.ndarray:
    """`base` (the person's colours at output size, resized with Lanczos) with the head area
    replaced by a Real-ESRGAN x2 version when the output is much bigger than the source
    crop. The head = hair top to below the chin, face box grown by STUDIO_ESRGAN_PAD_FACE."""
    scale = out_size[1] / (plan.box[3] - plan.box[1])
    rep["upscale"] = round(scale, 2)
    if scale < config.STUDIO_ESRGAN_MIN_SCALE:
        rep["esrgan"] = "not needed"
        return base
    pad = config.STUDIO_ESRGAN_PAD_FACE * face.box.width
    # Head box in the SOURCE (the crop may be rotated: take the head's bounding box there).
    x0 = face.box.x - pad
    x1 = face.box.x + face.box.width + pad
    y0 = min(plan.top_y, face.box.y) - pad
    y1 = face.key_points.chin.y + 0.6 * pad
    h, w = src01.shape[:2]
    x0, y0, x1, y1 = max(0, int(x0)), max(0, int(y0)), min(w, int(x1)), min(h, int(y1))
    if x1 <= x0 or y1 <= y0:
        return base
    region = src01[y0:y1, x0:x1]
    # CPU budget: a bigger head is first shrunk to STUDIO_ESRGAN_MAX_PX (it then has pixels
    # enough that x2 from fewer of them still adds detail); `k` = that shrink.
    k = min(1.0, float(np.sqrt(config.STUDIO_ESRGAN_MAX_PX / region[..., 0].size)))
    if k < 1.0:
        region = cv2.resize(region, (max(2, int(region.shape[1] * k)), max(2, int(region.shape[0] * k))),
                            interpolation=cv2.INTER_AREA)
    if 2.0 * k < config.STUDIO_ESRGAN_MIN_GAIN:
        rep["esrgan"] = f"skipped: the head would have to shrink x{k:.2f} first (no real gain)"
        return base
    up = esrgan(region)
    if up is None:
        rep["esrgan"] = "model missing"
        return base
    k = up.shape[1] / (2.0 * (x1 - x0))           # exact shrink after rounding (x2 included below)
    # The x2 head goes into a source-sized canvas at 2x, then through the plan's warp (with
    # the 2x folded into the matrix), so it lands exactly where the head is in the output.
    # up pixel (u, v) = source (x0 + u / (2k), y0 + v / (2k)).
    m = plan_matrix(plan, out_size).copy()
    m[:, 2] += m[:, :2] @ np.array([float(x0), float(y0)])
    m[:, :2] /= 2.0 * k
    head = cv2.warpAffine(up, m, out_size, flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_CONSTANT)
    weight = np.zeros(up.shape[:2], np.float32)
    edge = max(2, int(0.08 * min(up.shape[:2])))
    weight[edge:-edge, edge:-edge] = 1.0
    weight = cv2.GaussianBlur(weight, (0, 0), edge / 2)
    wt = cv2.warpAffine(weight, m, out_size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)[..., None]
    rep["esrgan"] = f"{x1 - x0}x{y1 - y0} px" + (f" (shrunk x{k:.2f} first)" if k < 0.999 else "")
    return np.clip(base * (1.0 - wt) + head * wt, 0.0, 1.0).astype(np.float32)


# ------------------------------------------------------------------ segmentation


def segment(rgb01: np.ndarray) -> dict[str, np.ndarray] | None:
    """Confidence masks (output size, 0-1) of the multiclass segmenter, or None."""
    seg = _segmenter()
    if seg is None:
        return None
    import mediapipe as mp

    img = np.ascontiguousarray(np.clip(rgb01 * 255.0 + 0.5, 0, 255).astype(np.uint8))
    res = seg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=img))
    h, w = rgb01.shape[:2]
    out = {}
    for name, m in zip(SEG_CLASSES, res.confidence_masks):
        a = m.numpy_view().astype(np.float32)
        out[name] = a if a.shape == (h, w) else cv2.resize(a, (w, h), interpolation=cv2.INTER_LINEAR)
    return out


# ------------------------------------------------------------------ face restoration


def gfpgan_weight(src_face_w: float) -> float:
    """Blend weight for GFPGAN: more for a small face (few pixels), less for a big one."""
    (w_small, w_big), (px_small, px_big) = config.STUDIO_GFPGAN_WEIGHT, config.STUDIO_GFPGAN_FACE_PX
    t = float(np.clip((src_face_w - px_small) / (px_big - px_small), 0.0, 1.0))
    return w_small + t * (w_big - w_small)


def restore_face(rgb01: np.ndarray, face: FaceData, weight: float, rep: dict) -> np.ndarray:
    """GFPGAN on the aligned face, pasted back with a soft mask at `weight`. Only GFPGAN's
    detail is used: its large-scale tone is swapped for the photo's own (same skin tone,
    same light, same person)."""
    s = _onnx("gfpgan_1.4.onnx")
    if s is None:
        rep["gfpgan"] = "model missing"
        return rgb01
    pts = np.array([face.landmarks[i][:2] for i in MESH_5], np.float32)
    m, _ = cv2.estimateAffinePartial2D(pts, FFHQ_512, method=cv2.LMEDS)
    if m is None:
        rep["gfpgan"] = "alignment failed"
        return rgb01
    aligned = cv2.warpAffine(rgb01, m, (512, 512), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    x = ((aligned - 0.5) / 0.5).transpose(2, 0, 1)[None].astype(np.float32)
    y = s.run(None, {s.get_inputs()[0].name: x})[0][0].transpose(1, 2, 0)
    restored = np.clip((y + 1.0) / 2.0, 0.0, 1.0)
    # Tone swap, in the template (512 px; the face is about 230 px wide there).
    sigma = config.STUDIO_GFPGAN_TONE_SIGMA_FACE * 230.0
    restored = restored - cv2.GaussianBlur(restored, (0, 0), sigma) + cv2.GaussianBlur(aligned, (0, 0), sigma)
    # Soft face mask in the template: an ellipse over the face, feathered.
    mask = np.zeros((512, 512), np.float32)
    cv2.ellipse(mask, (256, 290), (178, 218), 0, 0, 360, 1.0, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), config.STUDIO_GFPGAN_FEATHER * 512)
    # The blur runs past the template's edge (the chin sits near its bottom): fade the mask
    # to 0 at the edges, or its cut-off shows as a straight line across neck and hair.
    ramp = np.clip(np.minimum(np.arange(512), 511 - np.arange(512)) / 48.0, 0.0, 1.0).astype(np.float32)
    mask *= np.minimum(ramp[:, None], ramp[None, :])
    h, w = rgb01.shape[:2]
    inv = cv2.invertAffineTransform(m)
    back = cv2.warpAffine(restored, inv, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT)
    mk = cv2.warpAffine(mask, inv, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)[..., None]
    rep["gfpgan"] = f"weight {weight:.2f}"
    return np.clip(rgb01 + weight * mk * (back - rgb01), 0.0, 1.0).astype(np.float32)


# ------------------------------------------------------------------ retouch


def remove_old_wall(rgb01: np.ndarray, alpha: np.ndarray, face: FaceData, rep: dict) -> np.ndarray:
    """Old background kept in the mask along the outline (patches of a blue wall between
    strands, a cream wall in a bun): pixels near the outline whose colour is the LOCAL wall
    colour (measured just outside the person) rather than the hair's become background.
    The face (landmark hull, grown) is never touched. Returns the new alpha."""
    h, w = alpha.shape
    fw = float(face.box.width)
    lab = cv2.cvtColor(rgb01, cv2.COLOR_RGB2LAB)
    solid = (alpha > 0.5).astype(np.uint8)
    # Wall: clearly background, within reach of the person.
    near = cv2.dilate(solid, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * int(0.25 * fw) + 1,) * 2))
    wall = ((alpha < 0.02) & near.astype(bool)).astype(np.float32)
    if wall.sum() < 200:
        rep["old_wall_px"] = 0
        return alpha
    sigma = config.STUDIO_OLD_WALL_SIGMA_FACE * fw
    local = np.dstack([_norm_blur(lab[..., c], wall, sigma) for c in range(3)])
    seen = cv2.GaussianBlur(wall, (0, 0), sigma) > 0.02          # a wall colour was measured here
    # Hair colour: solid pixels above the eyes, outside the face.
    protect = cv2.dilate(face_hull_mask(face, (h, w)).astype(np.uint8),
                         np.ones((3, 3), np.uint8), iterations=max(1, int(0.06 * fw))).astype(bool)
    kp = face.key_points
    top = (alpha > 0.95) & ~protect
    top[int(max(0, (kp.left_eye.y + kp.right_eye.y) / 2)):, :] = False
    if top.sum() < 50:
        rep["old_wall_px"] = 0
        return alpha
    hair = np.median(lab[top], axis=0)
    d_wall = np.linalg.norm(lab - local, axis=2)
    d_hair = np.linalg.norm(lab - hair, axis=2)
    # Only along the outline: within STUDIO_OLD_WALL_DEPTH_FACE of the background.
    depth = cv2.distanceTransform(solid, cv2.DIST_L2, 5)
    edge = (alpha > 0.02) & (depth < config.STUDIO_OLD_WALL_DEPTH_FACE * fw)
    old = (edge & seen & ~protect & (d_wall < config.STUDIO_OLD_WALL_DIST)
           & (d_wall < config.STUDIO_OLD_WALL_RATIO * d_hair))
    # Hair / head only, not clothes: fully down to the chin, fading out over half a face
    # width below it (a hard row would leave a visible line across the hair).
    rows = np.clip(1.0 - (np.arange(h, dtype=np.float32) - kp.chin.y) / (0.5 * fw), 0.0, 1.0)
    rep["old_wall_px"] = int((old & (rows[:, None] > 0.5)).sum())
    soft = cv2.GaussianBlur(old.astype(np.float32), (0, 0), 1.0) * rows[:, None]
    return (alpha * (1.0 - np.clip(soft * 1.5, 0.0, 1.0))).astype(np.float32)


def refill_edge(rgb01: np.ndarray, alpha: np.ndarray, face: FaceData) -> np.ndarray:
    """No pale fringe on the hair outline. Near the outline the photo's hair is mixed with
    the old wall (flyaways over a white wall, pixels the model was unsure of): once the mask
    is smoothed that shows as a grey haze around the head. Within STUDIO_REFILL_BAND_FACE of
    the outline, a pixel LIGHTER than the hair deeper inside (normalised blur of the person
    eroded by that band) is moved towards that hair colour, fully at the outline, fading
    inwards. Darker pixels and the face are left alone, so light hair stays light."""
    fw = float(face.box.width)
    band = max(2.0, config.STUDIO_REFILL_BAND_FACE * fw)
    solid = (alpha > 0.95).astype(np.uint8)
    deep = cv2.erode(solid, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * int(band) + 1,) * 2)).astype(np.float32)
    if deep.sum() < 10:
        return rgb01
    num = _big_blur(rgb01 * deep[..., None], 1.5 * band)
    den = _big_blur(deep, 1.5 * band)
    inner = num / np.maximum(den, 1e-6)[..., None]
    depth = cv2.distanceTransform((alpha > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
    t = np.clip(1.0 - depth / band, 0.0, 1.0) * (alpha > 0) * (den > 0.01) * ~face_hull_mask(face, alpha.shape)
    lum = lambda x: x @ np.array([0.299, 0.587, 0.114], np.float32)          # noqa: E731
    lighter = np.clip((lum(rgb01) - lum(inner)) * 20.0, 0.0, 1.0)          # only lighter pixels
    t = (t * lighter)[..., None]
    return (rgb01 + t * (inner - rgb01)).astype(np.float32)


def drop_islands(alpha: np.ndarray, fw: float) -> tuple[np.ndarray, int]:
    """Bits of the mask not joined to the person (loose strands cut off by the clean-up,
    specks of the old background): pieces smaller than (STUDIO_ISLAND_MAX_FACE x face
    width)^2 px are removed, softly. Returns (alpha, pixels removed)."""
    solid = (alpha > 0.3).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    if n <= 1:
        return alpha, 0
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep = np.zeros(n, bool)
    keep[1:] = areas >= (config.STUDIO_ISLAND_MAX_FACE * fw) ** 2
    keep[1 + int(np.argmax(areas))] = True                        # the person
    gone = (labels > 0) & ~keep[labels]
    # Faint mask (below 0.3) more than STUDIO_FAINT_REACH_FACE from what is kept goes too:
    # the surroundings of removed pieces, and thin pale ghosts of cut-out strands.
    kept = keep[labels].astype(np.uint8)
    reach = max(2.0, config.STUDIO_FAINT_REACH_FACE * fw)
    d = cv2.distanceTransform(1 - kept, cv2.DIST_L2, 5)
    fade = np.clip(2.0 - d / reach, 0.0, 1.0)                 # 1 up to `reach`, 0 at twice it
    out = np.where(gone, 0.0, alpha * fade).astype(np.float32)
    return out, int(gone.sum())


def frequency_smooth(rgb01: np.ndarray, skin: np.ndarray, fw: float) -> np.ndarray:
    """Frequency-separation skin smoothing, on `skin` (0-1) only. Three bands: fine texture
    (pores) kept, the middle band (spots, uneven texture) reduced, the tone layer evened by a
    guided filter (blotches). The skin keeps its texture: it never looks plastic."""
    s_fine = max(0.6, config.STUDIO_FS_FINE_FACE * fw)
    s_mid = max(2.0, config.STUDIO_FS_MID_FACE * fw)
    low1 = cv2.GaussianBlur(rgb01, (0, 0), s_fine)
    tone = cv2.GaussianBlur(rgb01, (0, 0), s_mid)
    fine, mid = rgb01 - low1, low1 - tone
    r = max(2, int(round(config.STUDIO_FS_TONE_RADIUS_FACE * fw)))
    even = np.dstack([_guided_self(np.ascontiguousarray(tone[..., c]), r, config.STUDIO_FS_TONE_EPS) for c in range(3)])
    tone = tone + config.STUDIO_FS_TONE_EVEN * (even - tone)
    new = tone + (1.0 - config.STUDIO_FS_MID_REDUCE) * mid + fine
    return np.clip(rgb01 + skin[..., None] * (new - rgb01), 0.0, 1.0).astype(np.float32)


def face_curve(L: np.ndarray, face_L: float) -> tuple[np.ndarray, float]:
    """One gamma curve on L* that brings the face's median `face_L` up to
    STUDIO_FACE_L_TARGET (by at most STUDIO_FACE_L_MAX_LIFT; never down). Returns (curve
    applied to L, the face's new L*)."""
    target = min(config.STUDIO_FACE_L_TARGET, face_L + config.STUDIO_FACE_L_MAX_LIFT)
    if face_L >= target or face_L <= 1.0:
        return L, face_L
    g = np.log(target / 100.0) / np.log(face_L / 100.0)
    lifted = 100.0 * np.clip(L / 100.0, 0.0, 1.0) ** g
    # A plain gamma lifts the darkest tones most (dark hair turns grey): the lift fades in
    # over STUDIO_CURVE_TOE_L, so blacks stay black and the face gets the full curve.
    lo, hi = config.STUDIO_CURVE_TOE_L
    toe = np.clip((L - lo) / (hi - lo), 0.0, 1.0)
    return L + (lifted - L) * toe * toe * (3.0 - 2.0 * toe), target


def retouch(rgb01: np.ndarray, alpha: np.ndarray, face: FaceData, seg: dict | None,
            rep: dict) -> tuple[np.ndarray, np.ndarray]:
    """The studio retouch of the person's colours (RGB 0-1, output size). See the module
    docstring for the steps; everything is weighted by the person mask."""
    h, w = alpha.shape
    fw = float(face.box.width)
    person = np.clip(alpha, 0.0, 1.0).astype(np.float32)
    feats = feature_mask(face, (h, w), (0, 0), max(1, int(round(config.STUDIO_FEATURE_PAD_FACE * fw))))
    feats_soft = _feather(feats, max(1.0, 0.006 * fw))
    if seg is not None:
        skin = np.clip(seg["face_skin"] + seg["body_skin"], 0.0, 1.0) * (1.0 - seg["hair"])
        face_skin = seg["face_skin"]
        rep["skin_source"] = "segmenter"
    else:
        lab0 = cv2.cvtColor(rgb01, cv2.COLOR_RGB2LAB)
        skin = skin_mask(lab0, alpha, face, (0, 0), feats)
        face_skin = skin * face_hull_mask(face, (h, w)).astype(np.float32)
        rep["skin_source"] = "colour"
    skin = _feather(skin * (1.0 - feats_soft) * person, max(1.0, 0.004 * fw))
    face_skin = face_skin * (1.0 - feats_soft) * person

    # 1. frequency separation
    out = frequency_smooth(rgb01, skin, fw)

    lab = cv2.cvtColor(out, cv2.COLOR_RGB2LAB)
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    lit = face_skin > 0.5
    has_face = lit.sum() > 100
    face_L = float(np.median(L[lit])) if has_face else 55.0
    rep["face_L_in"] = round(face_L, 1)
    zone = _feather((skin > 0.3).astype(np.float32), 0.03 * fw) * person   # smooth skin zone
    # The face alone (the shadow lift below measures the face's light: far from the face that
    # measure means nothing, so it must not reach the neck or chest).
    face_zone = _feather((face_skin > 0.3).astype(np.float32), 0.03 * fw) * person

    # 2. cool / blue cast on the skin (evening window light)
    db = cast_shift(float(np.median(a[lit])), float(np.median(b[lit]))) if has_face else 0.0
    b = b + db * zone * np.clip(L / max(face_L, 1.0), 0.5, 1.0)
    rep["cast_db"] = round(db, 2)

    # 3. curves: the whole person, so face, neck and hair keep their relation
    curved, face_L2 = face_curve(L, face_L)
    L = L + person * (curved - L)
    rep["face_L_curve"] = round(face_L2, 1)

    # 4. face shadows lifted (large scale only) and 5. a soft pool of portrait light
    if has_face:
        illum = _norm_blur(L, lit.astype(np.float32), 0.12 * fw)
        ref = float(np.percentile(illum[lit], 75))
        L = L + config.STUDIO_SHADOW_LIFT * np.maximum(ref - illum, 0.0) * face_zone
    kp = face.key_points
    cx = (kp.left_eye.x + kp.right_eye.x) / 2
    cy = (kp.left_eye.y + kp.right_eye.y) / 2 - 0.1 * fw
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    sig = config.STUDIO_KEY_SIZE_FACE * fw
    pool = np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * sig * sig))
    # In proportion to L (light falling on it): skin brightens, dark hair barely changes.
    L = L + config.STUDIO_KEY_LIFT * pool * L * person

    # 6. black point (hair, pupils: a real black, not a flat grey)
    lips = _feather(_poly((h, w), _pts(face, LIPS, (0, 0))), max(1.0, 0.01 * fw))
    L, black_dl = black_point(L, person, np.maximum(zone, lips), config.STUDIO_BLACK_SHARE)
    rep["black_dL"] = round(black_dl, 2)

    # 7. local contrast: CLAHE on L*, less on skin
    clahe = cv2.createCLAHE(clipLimit=config.STUDIO_CLAHE_CLIP,
                            tileGridSize=(config.STUDIO_CLAHE_TILES, config.STUDIO_CLAHE_TILES))
    l8 = np.clip(L * 2.55 + 0.5, 0, 255).astype(np.uint8)
    lc = clahe.apply(l8).astype(np.float32) / 2.55
    mix = config.STUDIO_CLAHE_MIX * person * (1.0 - (1.0 - config.STUDIO_CLAHE_SKIN) * skin)
    # Dark hair: CLAHE equalises a dark tile into grey streaks, so it fades out below
    # STUDIO_CLAHE_DARK_L, and no pixel moves more than STUDIO_CLAHE_MAX_DL.
    mix = mix * np.clip((L - config.STUDIO_CLAHE_DARK_L[0])
                        / (config.STUDIO_CLAHE_DARK_L[1] - config.STUDIO_CLAHE_DARK_L[0]), 0.0, 1.0)
    L = L + mix * np.clip(lc - L, -config.STUDIO_CLAHE_MAX_DL, config.STUDIO_CLAHE_MAX_DL)

    # 8. vibrance: muted colours more than strong ones, little on skin
    c = np.sqrt(a * a + b * b)
    gain = 1.0 + config.STUDIO_VIBRANCE * np.clip(1.0 - c / 60.0, 0.0, 1.0) * (1.0 - 0.75 * skin) * person
    a, b = a * gain, b * gain

    # 9. eye whites and teeth
    lab_now = np.dstack([L, a, b]).astype(np.float32)
    sclera = sclera_mask(lab_now, face, (h, w), (0, 0))
    e = config.STUDIO_EYE_WHITE * sclera
    a = a * (1.0 - e)
    b = b + sclera * (config.STUDIO_EYE_WHITE_B - b) * np.where(b < config.STUDIO_EYE_WHITE_B, 1.0, config.STUDIO_EYE_WHITE)
    L = L + config.STUDIO_EYE_WHITE_LIFT * sclera * np.maximum(90.0 - L, 0.0)
    mouth = _poly((h, w), _pts(face, INNER_LIPS, (0, 0))).astype(bool)
    teeth = mouth & (L > max(face_L - 5.0, 45.0)) & (np.abs(a) < 18.0)
    t = _feather(teeth.astype(np.float32), max(0.6, 0.004 * fw))
    b = b - t * np.maximum(b - config.STUDIO_TEETH_B, 0.0) * 0.7
    L = L + config.STUDIO_TEETH_LIFT * t * np.maximum(92.0 - L, 0.0)
    rep["eye_white_px"] = int((sclera > 0.5).sum())
    rep["teeth_px"] = int(teeth.sum())

    res = cv2.cvtColor(np.dstack([np.clip(L, 0.0, 100.0), a, b]).astype(np.float32), cv2.COLOR_LAB2RGB)
    rep["skin_share"] = round(float((skin > 0.5).mean()), 4)
    return np.clip(res, 0.0, 1.0).astype(np.float32), skin


# ------------------------------------------------------------------ colour looks (3D LUTs)


def _smooth_s(x: np.ndarray, k: float) -> np.ndarray:
    """Gentle S-curve around 0.5 (k = strength, 0 = none); 0 and 1 stay put."""
    return x + k * (x - 0.5) * (1.0 - np.abs(2.0 * x - 1.0))


def _look_natural(rgb: np.ndarray) -> np.ndarray:
    # A touch of contrast and warmth in the highlights; colour almost as shot.
    out = _smooth_s(rgb, 0.10)
    y = out @ np.array([0.299, 0.587, 0.114], np.float32)
    out = out + (np.array([0.012, 0.004, -0.012], np.float32) * y[..., None])
    return _saturate(out, 1.03)


def _look_bright(rgb: np.ndarray) -> np.ndarray:
    # Airy: mid-tones lifted (a soft gamma), lower contrast, a little less colour, clean
    # neutral highlights.
    out = np.clip(rgb, 0.0, 1.0) ** 0.86
    out = _smooth_s(out, 0.04)
    return _saturate(out, 0.96)


def _look_warm(rgb: np.ndarray) -> np.ndarray:
    # Golden: warmer white balance, gold in the mid-tones, a little more colour.
    out = rgb * np.array([1.035, 1.0, 0.93], np.float32)
    y = out @ np.array([0.299, 0.587, 0.114], np.float32)
    mid = (1.0 - np.abs(2.0 * y - 1.0))[..., None]
    out = out + mid * np.array([0.015, 0.006, -0.01], np.float32)
    out = _smooth_s(np.clip(out, 0.0, 1.0), 0.08)
    return _saturate(out, 1.06)


def _saturate(rgb: np.ndarray, k: float) -> np.ndarray:
    y = (rgb @ np.array([0.299, 0.587, 0.114], np.float32))[..., None]
    return np.clip(y + k * (rgb - y), 0.0, 1.0)


LOOKS = {"natural": _look_natural, "bright": _look_bright, "warm": _look_warm}
_luts: dict[str, np.ndarray] = {}


def look_lut(name: str) -> np.ndarray:
    """The look as a 3D LUT (N x N x N x 3, indexed [r, g, b]), built once from LOOKS."""
    if name not in LOOKS:
        raise ValueError(f"unknown studio look {name!r}; one of {sorted(LOOKS)}")
    if name not in _luts:
        n = config.STUDIO_LUT_SIZE
        g = np.linspace(0.0, 1.0, n, dtype=np.float32)
        grid = np.stack(np.meshgrid(g, g, g, indexing="ij"), axis=-1)       # [r, g, b, 3]
        _luts[name] = np.clip(LOOKS[name](grid.reshape(-1, 3)).reshape(n, n, n, 3), 0.0, 1.0).astype(np.float32)
    return _luts[name]


def apply_look(rgb01: np.ndarray, name: str) -> np.ndarray:
    """The look on an RGB 0-1 image. Quantised to 8 bits (the output is 8-bit anyway), the
    LUT is applied once per DISTINCT colour (a portrait has a few hundred thousand), then
    mapped back: much faster than interpolating every pixel."""
    q = np.clip(np.rint(rgb01 * 255.0), 0, 255).astype(np.uint32)
    packed = (q[..., 0] << 16) | (q[..., 1] << 8) | q[..., 2]
    colours, inverse = np.unique(packed.ravel(), return_inverse=True)
    rgb = np.stack([(colours >> 16) & 255, (colours >> 8) & 255, colours & 255], axis=-1).astype(np.float32) / 255.0
    mapped = apply_lut(rgb[None], look_lut(name))[0]
    return mapped[inverse].reshape(rgb01.shape).astype(np.float32)


def apply_lut(rgb01: np.ndarray, lut: np.ndarray) -> np.ndarray:
    """Trilinear interpolation in the 3D LUT."""
    n = lut.shape[0]
    p = np.clip(rgb01, 0.0, 1.0) * (n - 1)
    i0 = np.minimum(p.astype(np.int32), n - 2)
    f = p - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    out = np.zeros_like(rgb01, dtype=np.float32)
    for dr in (0, 1):
        wr = fr if dr else 1.0 - fr
        for dg in (0, 1):
            wg = fg if dg else 1.0 - fg
            for db in (0, 1):
                wb = fb if db else 1.0 - fb
                out += wr * wg * wb * lut[r0 + dr, g0 + dg, b0 + db]
    return out


# ------------------------------------------------------------------ backdrop + composite


def backdrop(size: tuple[int, int], centre: tuple[float, float], seed: int = 7) -> np.ndarray:
    """A soft studio wall (RGB 0-1): radial gradient light-grey to white around `centre`,
    gentle vignette, fine noise. Generated, never a photo."""
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    diag = float(np.hypot(w, h))
    d = np.sqrt((xx - centre[0]) ** 2 + (yy - centre[1]) ** 2) / (config.STUDIO_WALL_RADIUS * diag)
    t = np.clip(d, 0.0, 1.0)
    t = t * t * (3.0 - 2.0 * t)                                     # smoothstep falloff
    c0 = np.array(config.STUDIO_WALL_CENTRE, np.float32) / 255.0
    c1 = np.array(config.STUDIO_WALL_EDGE, np.float32) / 255.0
    wall = c0 + t[..., None] * (c1 - c0)
    # Vignette: corners a little darker (distance from the photo's centre).
    v = ((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2
    wall *= (1.0 - config.STUDIO_WALL_VIGNETTE * np.clip(v / 2.0, 0.0, 1.0))[..., None]
    rng = np.random.default_rng(seed)
    wall += (rng.normal(0.0, config.STUDIO_WALL_NOISE / 255.0, (h, w)).astype(np.float32))[..., None]
    return np.clip(wall, 0.0, 1.0).astype(np.float32)


def _big_blur(x: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur with a large sigma, done at a quarter of the size (same look, ~16x faster)."""
    if sigma < 8:
        return cv2.GaussianBlur(x, (0, 0), sigma)
    h, w = x.shape[:2]
    small = cv2.resize(x, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
    return cv2.resize(cv2.GaussianBlur(small, (0, 0), sigma / 4), (w, h), interpolation=cv2.INTER_LINEAR)


def shoulder_shadow(alpha: np.ndarray, chin_y: float, fw: float) -> np.ndarray:
    """Soft shadow (0-1) behind the shoulders: the mask moved down and blurred, below the
    chin only."""
    h, w = alpha.shape
    drop = int(round(config.STUDIO_SHADOW_DROP * h))
    moved = np.zeros_like(alpha)
    moved[drop:] = alpha[:h - drop] if drop else alpha
    sh = _big_blur(moved, max(1.0, config.STUDIO_SHADOW_BLUR * h))
    rows = np.clip((np.arange(h, dtype=np.float32) - chin_y) / max(1.0, config.STUDIO_SHADOW_RAMP_FACE * fw), 0.0, 1.0)
    return (sh * rows[:, None]).astype(np.float32)


def sharpen(rgb01: np.ndarray, alpha: np.ndarray, skin: np.ndarray) -> np.ndarray:
    """Gentle unsharp mask on brightness, on the person, half on skin, never at the outline."""
    y = rgb01 @ np.array([0.299, 0.587, 0.114], np.float32)
    detail = y - cv2.GaussianBlur(y, (0, 0), config.STUDIO_SHARPEN_SIGMA)
    solid = (alpha > 0.98).astype(np.uint8)
    inner = cv2.GaussianBlur(cv2.erode(solid, np.ones((7, 7), np.uint8)).astype(np.float32), (0, 0), 1.5)
    k = config.STUDIO_SHARPEN_AMOUNT * inner * (1.0 - 0.5 * skin)
    return np.clip(rgb01 + (k * detail)[..., None], 0.0, 1.0).astype(np.float32)


# ------------------------------------------------------------------ the whole portrait


@dataclass
class Prepared:
    """The portrait before its colour look: person colours (retouched), mask, and what the
    wall step needs. All at the output size."""
    person: np.ndarray
    alpha: np.ndarray
    skin: np.ndarray
    face: FaceData
    grain: float
    report: dict
    timing: dict = field(default_factory=dict)


def _tick(timing: dict, name: str, t0: float) -> float:
    t = time.perf_counter()
    timing[name] = round((t - t0) * 1000.0, 1)
    return t


def prepare_portrait(image: np.ndarray, alpha: np.ndarray, foreground: np.ndarray, face: FaceData,
                     plan: CropPlan, out_size: tuple[int, int]) -> Prepared:
    """Everything up to the colour look (see the module docstring).
    image: the photo (RGB uint8); alpha / foreground: the background step's mask and edge-
    corrected colours (source size); plan: the studio crop; out_size: (w, h)."""
    timing: dict[str, float] = {}
    rep: dict = {"models": models_available()}
    t = time.perf_counter()
    m = plan_matrix(plan, out_size)
    # The foreground estimate only where the edge is soft: inside the person the photo's own
    # pixels (the estimate, computed at reduced size, is blotchy in dense hair).
    raw = image.astype(np.float32) / 255.0
    w_raw = np.clip((alpha.astype(np.float32) - 0.7) / 0.27, 0.0, 1.0)[..., None]
    fg_src = np.ascontiguousarray(foreground + w_raw * (raw - foreground), np.float32)
    person = cut_out(fg_src, plan, out_size, cv2.INTER_LANCZOS4)
    a = np.clip(cut_out(alpha.astype(np.float32), plan, out_size, cv2.INTER_LINEAR), 0.0, 1.0)
    if plan.pad.get("top"):
        a[above_photo(plan, out_size, *alpha.shape)] = 0.0
    face_out = face_in_output(face, m)
    t = _tick(timing, "crop_resize", t)

    person = upscaled_head(fg_src, plan, out_size, face, person, rep)
    t = _tick(timing, "upscale", t)

    seg = segment(person)
    t = _tick(timing, "segment", t)

    person = restore_face(person, face_out, gfpgan_weight(float(face.box.width)), rep)
    t = _tick(timing, "restore", t)

    a = remove_old_wall(person, a, face_out, rep)
    person, a, rep["hair"] = neat_hair(person, person, a, face_out, (0, 0))
    a, rep["islands_px"] = drop_islands(a, float(face_out.box.width))
    # Alpha must stay in [0, 1]: finish_portrait takes (1 - alpha) ** 0.5, and a value even
    # 1e-7 over 1 gives NaN there, which ends up as black pixels.
    a = np.clip(a, 0.0, 1.0).astype(np.float32)
    person = refill_edge(person, a, face_out)
    t = _tick(timing, "hair", t)

    # Grain of the photo as it is now (before smoothing), on the inner face.
    inner = cv2.erode(face_hull_mask(face_out, a.shape).astype(np.uint8),
                      np.ones((5, 5), np.uint8), iterations=max(1, int(0.03 * face_out.box.width))).astype(bool)
    grain = min(noise_sigma(cv2.cvtColor(person, cv2.COLOR_RGB2GRAY), inner), config.STUDIO_GRAIN_MAX)

    # Edge colours: the background step's foreground estimate (already unmixed from the old
    # wall). Not re-averaged from inside: that smeared the soft hair edge into blotches.
    person, skin = retouch(person, a, face_out, seg, rep)
    _tick(timing, "retouch", t)
    return Prepared(person, a, skin, face_out, grain, rep, timing)


def finish_portrait(p: Prepared, look: str) -> np.ndarray:
    """The look, the wall, shadow, light wrap, grain and sharpening: the finished portrait
    (RGB uint8, output size)."""
    t = time.perf_counter()
    h, w = p.alpha.shape
    fw = float(p.face.box.width)
    kp = p.face.key_points
    person = apply_look(p.person, look)
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2
    wall = backdrop((w, h), (w / 2.0, eye_y))
    wall *= (1.0 - config.STUDIO_SHADOW_OPACITY * shoulder_shadow(p.alpha, kp.chin.y, fw))[..., None]
    # Light wrap: the wall's light on the outer edge of the person (not the face).
    sw = max(0.5, config.STUDIO_PWRAP_WIDTH_FACE * fw)
    k = config.STUDIO_PWRAP_STRENGTH * (1.0 - cv2.GaussianBlur(p.alpha, (0, 0), sw))
    k = np.where((p.alpha > 0) & ~face_hull_mask(p.face, p.alpha.shape), k, 0.0)[..., None]
    person = person * (1.0 - k) + cv2.GaussianBlur(wall, (0, 0), 2 * sw) * k
    a = p.alpha[..., None]
    out = person * a + wall * (1.0 - a)
    # The photo's grain on the wall (and softly into the edge), so it is one picture.
    if p.grain > 0:
        rng = np.random.default_rng(11)
        n = rng.normal(0.0, p.grain, (h, w)).astype(np.float32)
        # max(0, ...): alpha 1.0000001 (float rounding) would give NaN = black pixels.
        out += (n * np.maximum(1.0 - p.alpha, 0.0) ** 0.5)[..., None]
    out = sharpen(np.clip(out, 0.0, 1.0), p.alpha, p.skin)
    p.timing[f"look_{look}"] = round((time.perf_counter() - t) * 1000.0, 1)
    return np.clip(np.rint(out * 255.0), 0, 255).astype(np.uint8)


def make_portrait(image: np.ndarray, alpha: np.ndarray, foreground: np.ndarray, face: FaceData,
                  plan: CropPlan, out_size: tuple[int, int], look: str) -> tuple[np.ndarray, np.ndarray, dict]:
    """(portrait RGB uint8, its mask, report) at `out_size`."""
    look_lut(look)                     # unknown look: error before the slow part
    p = prepare_portrait(image, alpha, foreground, face, plan, out_size)
    rgb = finish_portrait(p, look)
    report = {**p.report, "look": look, "grain": round(p.grain, 4), "timing_ms": p.timing}
    return rgb, p.alpha, report
