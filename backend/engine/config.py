"""All engine thresholds and tunable settings, in one place (CLAUDE.md rule 7).

Change values here and re-run `python eval/run_eval.py` to see the effect on accuracy.
"""
import os
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parent / "models"
# Demo studio portrait models (GFPGAN, Real-ESRGAN, MediaPipe multiclass segmenter), kept
# outside the repo: scripts/download_models.py --studio. Override with PHOTOONE_STUDIO_MODELS.
STUDIO_MODELS_DIR = Path(os.environ.get("PHOTOONE_STUDIO_MODELS", "F:/photo-one-models"))

# ---- Face detection (engine/face.py) ---------------------------------------
FACE_LANDMARKER_MODEL = MODELS_DIR / "face_landmarker.task"

# Detect up to 2 faces: we only need to know "one" vs "more than one".
MAX_FACES = 2

# MediaPipe confidence thresholds (0-1). 0.5 = MediaPipe defaults.
MIN_FACE_DETECTION_CONFIDENCE = 0.5  # face detector score to accept a face
MIN_FACE_PRESENCE_CONFIDENCE = 0.5   # landmark model's "is this really a face" score
MIN_TRACKING_CONFIDENCE = 0.5        # only used in video mode; kept for completeness
# Hide MediaPipe's harmless C++ start-up notices (printed once, when the model loads).
# Set to False when debugging MediaPipe itself.
SILENCE_MEDIAPIPE_STARTUP_LOG = True

# Second landmark pass on a portrait crop around the face (face.refine_face). On a wide photo
# MediaPipe placed the chin ~4 % of eye-to-chin too high; on a crop framed like a passport
# photo it lands on the chin edge (see DECISIONS). Crop: eye midpoint +/- this many eye-to-chin
# distances vertically, width = height * aspect.
FACE_REFINE = True
FACE_REFINE_HALF_HEIGHT_D = 2.2
FACE_REFINE_ASPECT = 0.78

# ---- Background removal (engine/background.py) ------------------------------
# Which model to use. Both are rembg's ONNX exports, downloaded by scripts/download_models.py.
# isnet-general-use: ~2 s per photo on a laptop CPU. birefnet-portrait: cleaner hair edges
# but ~2.5 min per photo on the same CPU, so it is an option, not the default (see DECISIONS).
BG_MODEL = "isnet-general-use"

# Per model: file, and the input normalisation the model was trained with
# (values copied from rembg's session code so our output matches rembg's).
# "sigmoid": BiRefNet outputs raw scores (logits); IS-Net already outputs 0-1-ish values.
BG_MODELS = {
    "birefnet-portrait": {
        "file": MODELS_DIR / "birefnet-portrait.onnx",
        "mean": (0.485, 0.456, 0.406),
        "std": (0.229, 0.224, 0.225),
        "sigmoid": True,
    },
    # 8-bit copy of birefnet-portrait made by scripts/quantize_model.py (MatMul weights int8;
    # its weights live in the .onnx.data file next to it). Same input normalisation.
    "birefnet-portrait-int8": {
        "file": MODELS_DIR / "birefnet-portrait-int8.onnx",
        "mean": (0.485, 0.456, 0.406),
        "std": (0.229, 0.224, 0.225),
        "sigmoid": True,
    },
    "isnet-general-use": {
        "file": MODELS_DIR / "isnet-general-use.onnx",
        "mean": (0.5, 0.5, 0.5),
        "std": (1.0, 1.0, 1.0),
        "sigmoid": False,
    },
}

# Model used for the FINAL (paid) files, made after payment by the worker's render_final job.
# Previews and checks keep BG_MODEL (fast). If this model fails (error, out of memory, timeout)
# the final files fall back to the BG_MODEL ones. The API setting FINAL_BG_MODEL overrides it.
# Default: the 8-bit BiRefNet (cleaner hair and shoulders, ~1-2 min per photo on a CPU, a few
# GB of RAM). FINAL_BG_MODEL="" (empty) = no re-render: the isnet files are final, released
# at payment, for a machine short of memory.
FINAL_BG_MODEL = "birefnet-portrait-int8"

# ONNX Runtime keeps a memory pool ("arena") of every buffer it ever needed; BiRefNet's peak
# is several GB, so on an 8 GB machine the pool itself runs out. These models run with the
# pool off: each buffer is freed after its layer (slightly slower, much lower peak).
BG_LOW_MEMORY_MODELS = {"birefnet-portrait", "birefnet-portrait-int8"}

# Both models take a fixed 1024 x 1024 input.
MODEL_INPUT = 1024

# Head-and-shoulders crop around the face box, in face-box widths/heights. The model only
# sees this crop: it is faster, and the person fills more of the model's input.
CROP_SIDE_FACTOR = 1.6    # this many face widths added on EACH side
CROP_TOP_FACTOR = 1.0     # face heights added above the face box (hair, hijab, turban)
CROP_BOTTOM_FACTOR = 1.6  # face heights added below the face box (neck, shoulders)

# alpha above this counts as "person" when finding regions and computing flags.
MASK_THRESHOLD = 0.5
# Holes inside the person smaller than this share of the face area (landmark hull) are filled
# (e.g. a shiny patch the model missed). Bigger gaps (arm-to-body) are real background.
HOLE_MAX_AREA_FRAC = 0.02
# ...but an enclosed patch of ANY size is filled if the model's mean alpha in it is at least
# this: a faint (semi-transparent) patch on the neck or chest is the person, while a real gap
# between arm and body has alpha close to 0.
SEMI_HOLE_MIN_MEAN_ALPHA = 0.15
# Every pixel more than this many px inside the person's outline is made fully opaque, so
# only the outer edge band can stay soft (no see-through patches inside the body).
INTERIOR_SOLID_PX = 6
# The kept region is grown by this many pixels before cutting the soft alpha, so the soft
# (semi-transparent) edge pixels just outside the 0.5 line survive.
KEEP_DILATE_PX = 3
# Gaussian blur on the final alpha, to soften a stair-stepped edge by about 1-2 px.
EDGE_FEATHER_SIGMA_PX = 1.0
# Half-width of the edge band, in pixels: the colour (spill) fix runs only here, and the
# "uncertain" share is measured here.
EDGE_BAND_PX = 6
# Guided filter on the edge band: alpha is re-fitted to the photo's own colour edges, which
# brings back hair strands. Radius in px; eps is the smoothing (guide scaled 0-1): smaller
# = follows the photo more closely, larger = smoother.
GUIDED_RADIUS_PX = 4
GUIDED_EPS = 1e-3
# Where the photo is flat (no brightness edge to follow), the model's soft ramp is steepened
# by this factor around 0.5 (1 = unchanged). The webcam test photo's ramp was ~10 px wide
# over identical grey hair and wall (a grey rim on white); x3 makes it ~3-4 px. PROVISIONAL.
HAIR_FLAT_SHARPEN = 3.0
# Halo fix: in the edge band, bright pixels get their alpha lowered if their colour is closer
# to the local background than to the person (e.g. a ceiling light or a light wall seen
# through the hair). It starts at HALO_MIN_LUMA (brightness 0-1) and is fully on from
# HALO_FULL_LUMA. Never applied inside the face landmark hull. Set both above 1.0 to turn off.
HALO_MIN_LUMA = 0.70
HALO_FULL_LUMA = 0.80
# Window (px, Gaussian sigma) used to estimate the local background / person colour for it.
# Must reach past a typical hair fringe (15-30 px) to clear background on one side and
# clear person on the other.
HALO_COLOUR_SIGMA_PX = 16.0
# ...and also wherever the nearby person and nearby background colours differ by at least
# HALO_MIN_CONTRAST (RGB distance, 0-1 scale), fully from HALO_FULL_CONTRAST: a mid-grey wall
# behind dark hair, which the brightness ramp above never reaches (the grey ring at the hair
# top, part 15 diagnosis). PROVISIONAL: tune with scripts/edge_debug.py.
HALO_MIN_CONTRAST = 0.15
HALO_FULL_CONTRAST = 0.30
# Hair zone only: the same colour projection may also RAISE alpha, where the nearby hair and
# nearby wall colours differ by at least HAIR_FILL_MIN_CONTRAST (fully from
# HAIR_FILL_FULL_CONTRAST; RGB distance, 0-1 scale). Dark hair on a dark wall of another hue
# (black hair, navy wall: the same brightness) is invisible to the brightness-only guided
# filter, which left it at alpha ~0.3: a light patch on white at the parting (dark_blue).
# Colour tells them apart. PROVISIONAL.
# The hair colour for it is the mean of a thin ring of solid pixels just inside the outline
# (from EDGE_BAND_PX to HAIR_FILL_RING_PX deep), over a HAIR_FILL_SIGMA_PX window: the halo
# step's wider person colour takes in skin at the parting and highlights, and is much lighter
# than the hair at the edge (dark_blue: 87,74,66 vs the edge hair's 36,33,28).
HAIR_FILL_MIN_CONTRAST = 0.08
HAIR_FILL_FULL_CONTRAST = 0.14
HAIR_FILL_RING_PX = 14
HAIR_FILL_SIGMA_PX = 8.0
# The projection only means something for colours near the wall-to-hair line: a pixel further
# than this from it (RGB distance, 0-1) is a third colour (the skin of a parting) and is left
# alone. Without it, light parting skin "projected" below 0 and was cut out as wall.
HAIR_FILL_MAX_OFF_LINE = 0.08
# Hair zone: see-through pixels inside the hair outline (gaps up to HAIR_HOLE_CLOSE_MODEL_PX
# model px closed) whose colour is far from the nearby wall are the person (the light skin of
# a parting that the model called background: a white notch on BiRefNet, dark_blue). Fully
# person from HAIR_HOLE_WALL_DIST_FULL, not at all below HAIR_HOLE_WALL_DIST_MIN (RGB
# distance, 0-1). Real see-through gaps show the wall's own colour, so they stay. PROVISIONAL.
HAIR_HOLE_CLOSE_MODEL_PX = 8
# Above the eye line the head is convex: dents in the outline up to this size (closing disk
# radius, in face widths) are filled. Black hair on a navy wall is close to the wall's colour
# at the parting, where the model cuts a dent (a white notch on white, BiRefNet on dark_blue).
# Only pixels at least HAIR_TOP_WALL_DIST_MIN from the nearby wall colour are filled (fully
# from _FULL; RGB distance 0-1): a pixel of the wall itself would show as a wall blotch.
# PROVISIONAL.
HAIR_TOP_CLOSE_FACE = 0.12
HAIR_TOP_WALL_DIST_MIN = 0.06
HAIR_TOP_WALL_DIST_FULL = 0.12
HAIR_HOLE_WALL_DIST_MIN = 0.15
HAIR_HOLE_WALL_DIST_FULL = 0.25
# Hair zone: mask pixels the model was unsure of (raw alpha below HAIR_UNSURE_MAX_ALPHA) more
# than HAIR_UNSURE_MAX_DIST_FACE face widths from every pixel it was sure of are dropped: a flap
# of wall or a curtain edge half-kept beside the head (isnet on the real upload: raw alpha at
# most ~0.89, ~40 px from the head). The hair's own soft edge is a few px from the sure hair.
# PROVISIONAL.
HAIR_UNSURE_MAX_ALPHA = 0.9
HAIR_UNSURE_MAX_DIST_FACE = 0.05
# Edge zones (background.zones), in eye-to-chin distances: the shoulder treatment starts
# SHOULDER_BELOW_CHIN below the chin and is fully on SHOULDER_RAMP further down.
SHOULDER_BELOW_CHIN = 0.3
SHOULDER_RAMP = 0.2
# Sizes in MODEL pixels (scaled to the photo by background.model_px). PROVISIONAL.
HAIR_CLOSE_MODEL_PX = 4         # hair zone: see-through pockets up to this radius are closed
SHOULDER_CLOSE_MODEL_PX = 6     # shoulder zone: notches up to this radius are closed
SHOULDER_SMOOTH_MODEL_PX = 1.5  # shoulder zone: outline smoothed with this Gaussian sigma
SHOULDER_EDGE_MODEL_PX = 1.0    # ...then given a soft edge about this wide
# Colour-spill fix (estimate_foreground) runs on the bounding box of the edge band plus this
# padding, shrunk so its long side is at most FG_MAX_SIDE px (speed; alpha stays full size).
FG_PAD_PX = 16
FG_MAX_SIDE = 1024
# Decontamination (background.decontaminate), PROVISIONAL:
# - edge colours are capped at the brightness of the brightest solid person pixel within
#   PERSON_LUMA_RADIUS_PX (it must reach past the EDGE_BAND_PX-deep edge), plus FG_LUMA_TOL;
# - in the hair zone, a pixel within WALL_BG_DIST (RGB distance, 0-1 scale) of the nearby
#   background colour and more than WALL_FG_DIST from the nearby hair colour is old wall
#   kept as hair, and is recoloured with the hair colour.
PERSON_LUMA_RADIUS_PX = 20
FG_LUMA_TOL = 0.0
WALL_BG_DIST = 0.08
WALL_FG_DIST = 0.15
# Alpha values in this range are "uncertain" (neither clearly person nor background).
UNCERTAIN_LOW = 0.1
UNCERTAIN_HIGH = 0.9
# Share of the face area (landmark hull) that must be foreground for face_fully_foreground.
FACE_FG_MIN_FRAC = 0.99

# ---- Edge-quality score (engine/edge_quality.py): a metric, never a check ------
# Halo: an edge pixel brighter than max(local person brightness, new background brightness)
# by more than this (0-1 scale).
EDGE_Q_HALO_TOL = 0.04
# "Person brightness nearby" = the brightest solid person pixel within this radius (px).
# Solid pixels sit at least EDGE_BAND_PX inside the outline, so it must reach past that.
EDGE_Q_PERSON_RADIUS_PX = 20
# A light fringe cannot be lighter than pure white, so halos are also counted on this dark
# probe background (it shows what the white hides).
EDGE_Q_PROBE_HEX = "#203050"
# Hair silhouette: the 0.5 outline with gaps up to this radius (px) closed. Inside it, alpha
# below EDGE_Q_OPAQUE counts as a hole (the old background shows through).
EDGE_Q_CLOSE_PX = 12
EDGE_Q_OPAQUE = 0.95
# "Grey" (old background kept as person): original colour within this RGB distance (0-1
# scale) of the local background colour, and more than EDGE_Q_GREY_FG_DIST from the local
# person colour.
EDGE_Q_GREY_BG_DIST = 0.08
EDGE_Q_GREY_FG_DIST = 0.15

# ---- Studio finish (engine/finish.py) ---------------------------------------
# Only for documents with edits_allowed and a background.target (AE, EU, IN): the person is
# already being composited onto a new background there. CA / GB / US photos are never touched.
# Nothing here reshapes the face or body; every step is a colour or edge-softness change.
# PROVISIONAL: tuned by eye on eval\quality.html (finish columns), not yet on a large set.
FINISH_ENABLED = True
# Tone: the old wall (pixels the model called background) is the reference, like a grey card.
# It is used only when it is light and nearly neutral: a coloured wall says nothing about the
# light. Wall = alpha below FINISH_WALL_MAX_ALPHA and at least FINISH_WALL_GAP_FACE face
# widths from the person (no hair spill); at least FINISH_WALL_MIN_FRAC of the crop box.
FINISH_WALL_MAX_ALPHA = 0.02
FINISH_WALL_GAP_FACE = 0.08
FINISH_WALL_MIN_FRAC = 0.05
FINISH_WALL_MIN_LUMA = 0.10          # linear light (0.10 = about 0.35 in sRGB): darker = not used
# Largest channel deviation from the wall's grey, in LINEAR light (casts look ~2.2x bigger
# there than in sRGB values: a warm-lit white wall, sRGB 215,200,175, is 0.24; a blue wall > 0.5).
FINISH_WB_MAX_WALL_CAST = 0.30
FINISH_WB_STRENGTH = 0.5             # share of the wall's cast removed (1 = make the wall grey)
FINISH_WB_MAX_GAIN = 0.08            # each channel's gain stays within 1 +/- this
# Exposure: lift (never darken) so the person's FINISH_EXPOSURE_PERCENTILE brightness reaches
# FINISH_EXPOSURE_TARGET (linear light), by at most FINISH_EXPOSURE_MAX_GAIN (1.25 = +1/3 stop).
# Based on the person's brightest parts (eye whites, clothes, highlights), not on skin tone.
FINISH_EXPOSURE_PERCENTILE = 99.0
FINISH_EXPOSURE_TARGET = 0.80
FINISH_EXPOSURE_MAX_GAIN = 1.25
# Skin-tone guard: the face (landmark hull) may change by at most this much on average
# (CIELAB: L 0-100; a/b colour distance). A larger change scales the whole tone correction
# down, so a skin tone is never "corrected" towards some other skin tone.
FINISH_SKIN_MAX_DL = 5.0
FINISH_SKIN_MAX_DAB = 3.0
# Colour-noise reduction: edge-preserving (bilateral) blur of the two colour channels only
# (YCrCb Cr/Cb); brightness detail is not touched. Sigma in source px; colour sigma 0-1 scale.
FINISH_CHROMA_SIGMA_PX = 2.0
FINISH_CHROMA_SIGMA_COLOR = 0.04
# Edge softness: the cut-out edge is softened to match how soft the PHOTO is across the same
# outline (where person and old wall differ in brightness by at least FINISH_EDGE_MIN_CONTRAST,
# 0-1: elsewhere the photo shows no edge to measure). Blur sigmas come from the re-blur
# gradient ratio (sigma = r / sqrt(R^2-1) for a Gaussian edge re-blurred by r) on edge ridges
# (local gradient maxima); the median over the outline is used (FINISH_EDGE_PERCENTILE is for
# edge_sigma's general use: the top (100 - p) % of ridges). Needs FINISH_EDGE_MIN_POINTS
# outline points. Extra blur = sqrt(photo^2 - alpha^2), at most FINISH_EDGE_MAX_SIGMA_FACE face
# widths, and only inside background.colour_band (edge colours estimated: no old wall leaks in).
FINISH_EDGE_REBLUR_SIGMA = 2.0
FINISH_EDGE_PERCENTILE = 98.0
FINISH_EDGE_MIN_CONTRAST = 0.12
FINISH_EDGE_MIN_POINTS = 50
FINISH_EDGE_MAX_SIGMA_FACE = 0.004
# alpha below this after softening becomes exactly 0, so the background stays exactly target.
FINISH_ALPHA_FLOOR = 0.002
# Grain: the edge colours were REPLACED by a smooth estimate (estimate_foreground, at reduced
# resolution) and the new background is flat, so the edge band has none of the photo's grain.
# The photo's noise is measured on flat face skin (high-pass with FINISH_GRAIN_HP_SIGMA px, so
# the blotchy 2-3 px noise of webcam JPEGs counts too; robust MAD) and added in full to the
# band, as brightness-only noise with the same grain size (white noise blurred by
# FINISH_GRAIN_CORR_PX, rescaled). Never added to the background. Fixed seed: same photo,
# same file.
FINISH_GRAIN_HP_SIGMA = 2.0
FINISH_GRAIN_CORR_PX = 1.0
FINISH_GRAIN_MAX_SIGMA = 0.03        # 0-1 scale
FINISH_GRAIN_SEED = 20261209
# Light wrap: the new background's colour lightly blended into the person's outer edge, as if
# the backdrop lit it, so the person sits in the new background instead of on top of it.
# Weight = STRENGTH * (1 - blurred alpha), blur sigma in face widths. Never inside the face.
FINISH_WRAP_STRENGTH = 0.15
FINISH_WRAP_WIDTH_FACE = 0.012
# Sharpening AFTER the resize to the output size (unsharp mask on brightness only), output px.
# Not within FINISH_SHARPEN_EDGE_GUARD_PX of the outline (no dark/light rim on the background);
# differences below FINISH_SHARPEN_THRESHOLD (0-255) are left alone (no sharpened noise).
# Deliberately faint: phone cameras already sharpen their JPEGs, and 0.35 / 0.8 px / 2 made hair
# and skin look crunchy on a real phone photo (2026-12-09). This only restores what the
# downscale softened.
FINISH_SHARPEN_SIGMA_PX = 0.6
FINISH_SHARPEN_AMOUNT = 0.10
FINISH_SHARPEN_THRESHOLD = 4.0
FINISH_SHARPEN_EDGE_GUARD_PX = 2
# After the resize, output pixels whose (resized) alpha is below this are set to exactly the
# target colour: pure white stays 255,255,255 (resampling ringing cannot tint it).
FINISH_BG_EXACT_ALPHA = 0.01

# ---- Top of head (engine/head.py) ------------------------------------------
# hair_top scans a column band of +/- this share of the face width around the face centre...
HAIR_BAND_HALF_WIDTH = 0.40
# ...and stops at the first row where at least this share of the band is foreground.
HAIR_ROW_MIN_FRAC = 0.15
# crown = eye midpoint + CROWN_K * eye-to-chin distance, along the face's own up direction
# (upright face: eye_y - CROWN_K * (chin_y - eye_y)). 1.0 = eyes halfway down the head.
CROWN_K = 1.0
# Confidence falls to 0 when hair top and crown estimate differ by this many eye-to-chin
# distances.
HEAD_DISAGREE_SCALE = 0.5

# ---- Crop (engine/crop.py) ---------------------------------------------------
# The head is scaled to the MIDDLE of the document's head.height_pct range. The space left
# over above + below the head is split: this share goes above the head top, the rest below
# the chin. 0.42 puts slightly less space above than below, like official sample photos.
HEAD_TOP_MARGIN_SHARE = 0.42
# Never cut the hair top: whatever the split above gives, at least this % of the output
# height stays clear above the head top (the box moves up; below the chin there is room,
# as no document's head range goes near 100 %). Studio framing has its own margin. 8 %: with
# an 80-85 % head (in-passport as edited in the admin panel) the split gave ~7 %, and a
# bright hair top on white then looked cut off. Only head targets above ~81 % are affected.
CROP_MIN_HEADROOM_PCT = 8.0
# Straighten (rotate so the eyes are level) only if the eye-line roll is at least this many
# degrees, and only for documents with edits_allowed. Smaller tilts are left alone: rotating
# resamples the whole photo for no visible gain.
STRAIGHTEN_MIN_DEG = 0.5
# The crop may reach this many source pixels outside the photo and still count as "inside"
# (rounding). Beyond it: pad (edits allowed) or refuse (edits not allowed).
CROP_EDGE_TOLERANCE_PX = 1.0

# ---- Export (engine/export.py) -----------------------------------------------
# JPEG quality is searched in this range; the highest quality that meets max_kb is kept.
JPEG_QUALITY_MIN = 40
JPEG_QUALITY_MAX = 95
# Chroma subsampling passed to Pillow: 0 = 4:4:4, 1 = 4:2:2, 2 = 4:2:0 (the JPEG standard
# default; colour detail at half resolution, about 1/3 smaller files).
JPEG_SUBSAMPLING = 2
# What "1 KB" means in the rules. Offices do not say, so each limit uses the STRICTER
# reading: max_kb with 1000 bytes (smaller limit), min_kb with 1024 bytes (larger limit).
# A file inside both readings passes whichever one the office's upload form uses.
KB_BYTES_FOR_MAX = 1000
KB_BYTES_FOR_MIN = 1024
# crop: false outputs (UK digital) that are still over max_kb at JPEG_QUALITY_MIN are shrunk
# by this factor per step (never below the output's minimum size).
UNCROPPED_SHRINK_STEP = 0.9

# ---- Print sheet (engine/sheet.py) -------------------------------------------
# A 6 x 4 inch photo-lab print, landscape, at 300 dpi = 1800 x 1200 px.
SHEET_WIDTH_IN = 6.0
SHEET_HEIGHT_IN = 4.0
SHEET_DPI = 300
SHEET_MARGIN_PX = 30          # empty border around the sheet (0.1 in): labs trim edges
SHEET_GAP_PX = 24             # space between copies, where the cut marks go
SHEET_TEXT_STRIP_PX = 36      # strip at the bottom for the "Photo One · ..." text
SHEET_TEXT_SIZE_PX = 22
SHEET_TEXT_RGB = (120, 120, 120)
SHEET_CUT_MARK_PX = 14        # length of each cut-mark line
SHEET_CUT_MARK_RGB = (160, 160, 160)
SHEET_CUT_MARK_WIDTH_PX = 1
SHEET_CUT_MARK_OFFSET_PX = 3  # gap between the photo corner and its cut mark
SHEET_JPEG_QUALITY = 95

# ---- Verify (engine/pipeline.py) ---------------------------------------------
# The eye midpoint must be within this share of the output width from the centre line.
VERIFY_CENTRE_TOL = 0.03

# ---- Quality checks (engine/checks.py) ---------------------------------------
# PROVISIONAL values, set on the few photos in eval/photos (see DECISIONS.md, part 5). Re-tune
# against the eval set. A document can override any of these with "quality_overrides" in its
# rule JSON (same key names; an unknown key is an error at load time).
# "_warn" = above/below this the check warns, "_fail" = it fails.
QUALITY: dict[str, float] = {
    # pose (degrees; face.py's pose angles)
    "yaw_max_deg": 8.0,                 # turned left/right: fail above
    "pitch_max_deg": 10.0,              # chin up/down: fail above
    "roll_max_no_edit_deg": 4.0,        # edits not allowed (we may not straighten): fail above
    "roll_max_straighten_deg": 15.0,    # edits allowed: we straighten; warn above (large rotation
                                        # = big resample and more padding)
    # eyes_open: EAR = eye opening / eye width from landmarks (open ~0.25-0.35, closed ~0.1);
    # blink = MediaPipe eyeBlink blendshape (0-1); look_down = eyeLookDown blendshape (0-1).
    # The more-closed eye counts.
    "ear_fail": 0.12,                   # EAR below this: closed, fail on its own (eyes_closed 0.02)
    "ear_low": 0.18,                    # EAR below this: narrowed; fails if blink or look-down agrees
                                        # (eyes_half 0.138; fixture, open but narrowed, 0.20)
    "blink_fail": 0.60,                 # blink at or above this: closed, fail on its own
    "blink_mid": 0.40,                  # blink at or above this: half-closed signal (eyes_half 0.44, fixture 0.31)
    "look_down_max": 0.45,              # look-down at or above this: lids lowered signal (eyes_half 0.48, fixture 0.43)
    # gaze: iris centre offset from the eye's centre, as a share of the eye width (0 = centred)
    "gaze_warn": 0.08,
    "gaze_fail": 0.14,
    # expression: smile = mean mouthSmile blendshape; mouth gap = inner-lip gap / eye-to-chin
    "smile_warn": 0.35,
    "smile_fail": 0.85,                  # the blendshape is sensitive: a closed-mouth near-neutral face
                                        # scored 0.78 (fixture), so only a clear smile fails
    "mouth_gap_warn": 0.04,
    "mouth_gap_fail": 0.08,
    # sharpness: Laplacian variance of the face, resized to SHARPNESS_FACE_WIDTH_PX wide and
    # contrast-normalised to SHARPNESS_NORM_STD. Labelled set (part 6b): blurred variants
    # 4.8 / 7.0; every photo that is not blurred 39-246 (lowest: classroom rotated 8 deg).
    "sharpness_warn": 25.0,
    "sharpness_fail": 15.0,
    # exposure: mean face luma (0-255) and share of face pixels at >= CLIP_LUMA
    "face_luma_min": 60.0,
    "face_luma_max": 215.0,
    "clipped_warn": 0.02,
    "clipped_fail": 0.08,
    # lighting: darker half / brighter half of the face (median luma); 1 = even
    "light_ratio_warn": 0.60,           # ordinary room light measured 0.67-0.84
    "light_ratio_fail": 0.45,
    # resolution: output px per source px of the most-enlarged output (1 = no enlargement)
    "upscale_warn": 2.0,
    "upscale_fail": 3.0,
    # framing: gap between face edge and the SOURCE photo's side, in face widths (a cheek cut
    # off by the camera frame)
    "side_margin_min": 0.05,
    # head_touches_side: share of the head's rows (head top to chin) in which the person mask
    # (alpha > 0.5, so thin wisps do not count) reaches the OUTPUT's left or right edge; fail
    # above. Long hair along the side of the face reaches the edge in some rows on most
    # people at tight head sizes, so only contact along a large part of the head fails.
    # Eval (eu-schengen-visa): eyes_half 0.20, eyes_closed 0.34, classroom 0.40 pass;
    # tilted_smile (ear and hair off the side) 0.68 fails.
    "head_side_touch_max": 0.50,        # hair over this share of rows: WARN only (hair can be tied back)
    # ...but if the FACE outline (landmarks: forehead, cheeks, chin; no hair or ears) comes
    # within this many face widths of the output's side, part of the face is cut off: FAIL.
    "head_side_face_margin_min": 0.02,
    # background (edits NOT allowed: the real background is checked)
    "bg_texture_max": 6.0,              # mean |luma - local average|: objects, patterns, edges
    "bg_range_max": 40.0,               # p95-p5 of smoothed luma: shadows, uneven light
    "bg_min_frac": 0.05,                # share of the crop that must be visible background to judge
    # contrast (background replaced): share of the hair or clothes edge ring whose colour is
    # within contrast_de_min (CIE76 delta E) of the new background colour
    "contrast_de_min": 24.0,            # white top on white: 68 % of the ring; patterned top: 4 %
    "contrast_share_warn": 0.4,
    # mask_quality: share of the edge band with uncertain alpha (background.py)
    "uncertain_edge_warn": 0.60,        # every eval photo measured 0.46-0.52: not yet discriminating
}

# Fixed measurement settings (not pass/fail limits, so not overridable per document).
HEAD_SIDE_EDGE_FRAC = 0.005            # "touches the side" = mask within this share of the output width
HEAD_SIDE_ROWS_BELOW_EYES = 1.0        # head_touches_side rows end this share of eye-to-chin below the
                                       # eyes: 1.0 = at the chin (hair below the chin is ignored)
SHARPNESS_FACE_WIDTH_PX = 256         # face resized to this width before the Laplacian
SHARPNESS_NORM_STD = 50.0              # face crop's luma scaled to this std first (contrast-independent)
SHARPNESS_MIN_STD = 5.0                # ...but never divided by less than this (flat crop: no fake detail)
CLIP_LUMA = 250                        # luma at or above this counts as clipped (washed out)
BG_ANALYSIS_MAX_SIDE = 480             # background analysed at this size (speed; it is smooth)
BG_ALPHA_MAX = 0.1                     # alpha below this = background pixel...
BG_ERODE_FRAC = 0.03                   # ...and at least this share of the image width from the person
BG_TEXTURE_SIGMA_FRAC = 0.01           # local-average blur for texture, share of the analysed width
BG_SMOOTH_SIGMA_FRAC = 0.05            # blur for the evenness range, share of the analysed width
CONTRAST_RING_FRAC = 0.12              # edge ring depth inside the person, in face widths
# Background colour families (CIELAB: L 0-100, chroma = sqrt(a^2 + b^2)), used for
# background.accepted. b_min/b_max = yellowness (cream is a warm, slightly yellow white).
BG_COLOUR_FAMILIES: dict[str, dict[str, float]] = {
    "white":      {"L_min": 82, "chroma_max": 10},
    "off_white":  {"L_min": 78, "chroma_max": 16},
    "light":      {"L_min": 72, "chroma_max": 25},
    "light_grey": {"L_min": 60, "L_max": 90, "chroma_max": 8},
    "cream":      {"L_min": 78, "chroma_max": 28, "b_min": 6, "b_max": 30},
}


# ------------------------------------------------------------------ demo studio mode
# engine/studio.py. A DEMO look: studio portrait framing and a retouch. NOT for official
# documents (head size outside the document's range; passport offices do not accept
# retouched faces). Used only when the API runs with DEMO_STUDIO set.
# Framing: head (top of hair to chin) this % of the output height (the crop aims at the
# middle), with STUDIO_TOP_MARGIN_PCT of the height above the hair; face centred left-right.
# A studio portrait: head and upper chest (head 40-45 % of the height, cut at mid-chest).
# Every studio photo is a 3:4 portrait (STUDIO_OUTPUTS), whatever the document.
# If the photo does not reach far enough below the chin (a webcam, a close phone photo), the
# head is made larger, up to STUDIO_HEAD_PCT_MAX, so the crop ends where the photo does.
STUDIO_HEAD_PCT = (38.0, 42.0)      # head (hair top to chin) % of the photo height: ~40
# 80: a photo that ends just below the chin gives a head-and-shoulders portrait rather than
# an invented chest (the photo's own pixels are never smeared down to fill the frame).
STUDIO_HEAD_PCT_MAX = 80.0
# Small, even space above the hair.
STUDIO_TOP_MARGIN_PCT = 8.0
# The camera page's oval is sized for this head % of its 3:4 frame: the middle of
# STUDIO_HEAD_PCT, so the guide never asks anyone to come closer than needed.
STUDIO_CAMERA_HEAD_PCT = 40.0
# Camera distance, as the head's share of the CAMERA frame height (not the guide frame):
# "move closer" only below STUDIO_CAMERA_CLOSER_PCT, "move back" above STUDIO_CAMERA_BACK_PCT,
# when the hair top or chin is cut off, or when there is not enough of the person below the
# chin for a portrait with the head at STUDIO_CAMERA_ROOM_PCT of it (the chest would be
# missing: the server would have to make the head bigger). ROOM = the top of STUDIO_HEAD_PCT:
# with 8 % above the hair that is (92 / 42 - 1) = 1.2 head heights below the chin. A person
# at a normal laptop distance (head ~25-40 % of the webcam frame, chest visible) is accepted;
# a closer one (head ~55 % of the frame, chest cut off) is asked to sit back.
STUDIO_CAMERA_CLOSER_PCT = 20.0
STUDIO_CAMERA_BACK_PCT = 50.0
STUDIO_CAMERA_ROOM_PCT = STUDIO_HEAD_PCT[1]
STUDIO_ASPECT = (3, 4)               # width : height of every studio photo (STUDIO_OUTPUTS)
# The studio files: a 3:4 portrait for screens and the same at print size (30 x 40 mm,
# 600 dpi, for the print sheet). The portrait is rendered once at the largest size.
STUDIO_OUTPUTS = [
    {"id": "digital", "kind": "digital", "width_px": 1350, "height_px": 1800, "crop": True,
     "formats": ["jpg"]},
    {"id": "print", "kind": "print", "width_mm": 30, "height_mm": 40, "dpi": 600, "crop": True,
     "formats": ["jpg"]},
]
# The background model's head-and-shoulders box reaches this many face heights below the
# face in studio mode (normal: CROP_BOTTOM_FACTOR): the portrait goes down to mid-chest.
STUDIO_BG_CROP_BOTTOM_FACTOR = 2.6
STUDIO_BG_CROP_SIDE_FACTOR = 2.0
STUDIO_BACKGROUND = "#FFFFFF"
# Edge: no grey or white fringe: edge colours (alpha below
# STUDIO_EDGE_SOLID_ALPHA) are taken from the solid person just inside (average within
# STUDIO_EDGE_COLOUR_SIGMA_FACE face widths), never from the old wall.
STUDIO_EDGE_SOLID_ALPHA = 0.95
STUDIO_EDGE_COLOUR_SIGMA_FACE = 0.02
# Neat hair silhouette (hair only: where hair-coloured pixels are dense, never the face, ears
# or clothes). Opening with a disk of STUDIO_HAIR_OPEN_FACE face widths removes frizz and
# loose curls at the outline; closing with STUDIO_HAIR_CLOSE_FACE fills the see-through gaps
# between curls (and holes enclosed by hair are filled); the outline is then smoothed with
# a blur of STUDIO_HAIR_SMOOTH_FACE and given a soft edge of STUDIO_HAIR_EDGE_FACE.
# Hair-coloured: within STUDIO_HAIR_COLOUR_DIST (Lab) of the solid hair's median colour;
# hair region: their density (blur STUDIO_HAIR_REGION_SIGMA_FACE) at least
# STUDIO_HAIR_REGION_MIN. Old wall kept in the mask (glints, a patch in the curls below the
# chin): nearly grey (chroma below STUDIO_GLINT_MAX_CHROMA), STUDIO_GLINT_MIN_DL lighter
# than the hair and at least STUDIO_WALL_MIN_L, reaching the real background within
# STUDIO_WALL_TOUCH_FACE, bordered by hair and not too big (so a white top or a white pattern
# on dark clothes stays): it becomes background. Small gaps are then closed with hair; big
# removed areas stay open (white), as a real gap between curls does.
STUDIO_HAIR_OPEN_FACE = 0.015
STUDIO_HAIR_CLOSE_FACE = 0.05
STUDIO_HAIR_SMOOTH_FACE = 0.012
STUDIO_HAIR_HOLE_MAX_FACE = 0.06    # holes up to (this x face width)^2 px are filled
STUDIO_HAIR_EDGE_FACE = 0.004
STUDIO_HAIR_COLOUR_DIST = 22.0
STUDIO_HAIR_REGION_SIGMA_FACE = 0.04
STUDIO_HAIR_REGION_MIN = 0.35
STUDIO_GLINT_MIN_DL = 15.0
STUDIO_GLINT_MAX_CHROMA = 10.0      # Lab chroma: the wall is nearly grey, skin highlights are warm
STUDIO_WALL_MIN_L = 40.0            # and at least this light (L*)
STUDIO_WALL_TOUCH_FACE = 0.015      # a wall area must reach the real background within this
STUDIO_WALL_HAIR_BORDER = 0.6       # ... and be bordered by hair (share of its person border)
STUDIO_WALL_PASSES = 4              # wall behind one strand reaches the background on the next pass
STUDIO_WALL_MAX_FACE = 0.5          # ... and be at most (this x face width)^2 px: a white top
                                    # with hair falling over it is bigger and stays
STUDIO_FACE_PROTECT_FACE = 0.06     # face hull grown by this (ears, sideburns): never changed
# Studio tone helpers (engine/studio.py), used by the portrait's retouch:
# - Cast: natural skin has a warm hue. If the clear skin's median b* (yellowness) is below
#   max(STUDIO_SKIN_MIN_B, a* x STUDIO_SKIN_B_PER_A) (cool / blue light, e.g. evening window
#   light indoors), b* is raised by the gap, at most STUDIO_CAST_MAX_DB, on the skin zone.
# - Black point: the person's darkest STUDIO_BLACK_PERCENTILE % (hair, pupils) is taken
#   down towards L* STUDIO_BLACK_L, by at most STUDIO_BLACK_MAX_DL (x STUDIO_BLACK_SHARE),
#   rolling off to no change STUDIO_BLACK_PIVOT_DL above it; on skin only
#   STUDIO_BLACK_SKIN_SHARE of that (the face is not darkened). Removes the flat, grey look.
# - Eye whites: their b* is pulled to STUDIO_EYE_WHITE_B (clean, never blue).
STUDIO_SKIN_MIN_B = 9.0
STUDIO_SKIN_B_PER_A = 0.85          # b*/a* = tan(40 deg): hue angle of 40 deg at least
STUDIO_CAST_MAX_DB = 8.0
STUDIO_BLACK_PERCENTILE = 1.0
STUDIO_BLACK_L = 10.0
STUDIO_BLACK_MAX_DL = 14.0
STUDIO_BLACK_PIVOT_DL = 35.0
STUDIO_BLACK_SKIN_SHARE = 0.35
STUDIO_EYE_WHITE_B = 1.5
STUDIO_FEATURE_PAD_FACE = 0.02      # eyes / brows / lips protected with this margin
# Skin = colour within this Mahalanobis distance of the cheeks' colour (fully), fading to 0 at
# STUDIO_SKIN_DIST_MAX; only near the face (STUDIO_SKIN_REACH_FACE face widths around it).
STUDIO_SKIN_DIST_FULL = 2.5
STUDIO_SKIN_DIST_MAX = 4.0
STUDIO_SKIN_REACH_FACE = 1.0

# ------------------------------------------------------------------ studio portrait
# engine/portrait.py: the demo studio portrait (STUDIO_DEMO). Sizes "_FACE" are in face widths
# (measured at the output size), so they scale with the photo.
#
# Quality checks in studio mode: passport rules do not apply. Only these checks are made;
# "one face" can fail, the others only warn.
STUDIO_CHECKS = ("one_face", "eyes_open", "sharpness", "exposure", "resolution")
STUDIO_CHECKS_FAIL = ("one_face",)
# Colour looks (3D LUTs built in code, engine/portrait.py LOOKS); STUDIO_LOOK is the default.
STUDIO_LOOK = "natural"
STUDIO_LUT_SIZE = 33
#
# Upscaling (Real-ESRGAN x2) when the output is more than STUDIO_ESRGAN_MIN_SCALE x the
# source crop: only on the head (hair, face, ears) grown by STUDIO_ESRGAN_PAD_FACE face widths
# on each side; the body and the old background do not need it. Pasted back with a soft edge.
STUDIO_ESRGAN_MIN_SCALE = 1.25
STUDIO_ESRGAN_PAD_FACE = 0.3
STUDIO_ESRGAN_MAX_PX = 160_000      # at most this many source pixels go in (CPU time, ~8 s)
STUDIO_ESRGAN_MIN_GAIN = 1.3        # skipped if shrinking to the budget leaves less than this x
#
# Old wall kept in the mask along the outline (portrait.remove_old_wall): within
# STUDIO_OLD_WALL_DEPTH_FACE of the background, colour within STUDIO_OLD_WALL_DIST (Lab) of
# the local wall colour (measured over STUDIO_OLD_WALL_SIGMA_FACE) and closer to it than
# STUDIO_OLD_WALL_RATIO x the distance to the hair colour: background.
STUDIO_OLD_WALL_DEPTH_FACE = 0.08
STUDIO_OLD_WALL_SIGMA_FACE = 0.06
STUDIO_OLD_WALL_DIST = 14.0
STUDIO_OLD_WALL_RATIO = 0.6
# Loose pieces of the mask smaller than (this x face width)^2 px are dropped (portrait.drop_islands).
STUDIO_ISLAND_MAX_FACE = 0.35
# Hair outline (portrait.refill_edge): within this many face widths of the outline, pixels
# lighter than the hair deeper inside are moved towards it (no pale fringe).
STUDIO_REFILL_BAND_FACE = 0.03
STUDIO_FAINT_REACH_FACE = 0.015     # faint edge alpha further than this from the person: dropped
#
# Face restoration (GFPGAN v1.4, 512 x 512 aligned face). Blended at a weight that depends on
# how many pixels the face had in the photo: a small / soft face gets more of GFPGAN, a big
# sharp one less (it would only lose its own real detail). Weight STUDIO_GFPGAN_WEIGHT[0] at
# a source face width of STUDIO_GFPGAN_FACE_PX[0] or less, down to [1] at [1] or more.
# Only GFPGAN's detail is kept: its large-scale tone and colour (blur over
# STUDIO_GFPGAN_TONE_SIGMA_FACE) are replaced by the photo's own, so the skin tone, the light
# and the person stay the same. The face mask's edge is soft (STUDIO_GFPGAN_FEATHER, share of
# the 512 template).
STUDIO_GFPGAN_WEIGHT = (0.7, 0.35)
STUDIO_GFPGAN_FACE_PX = (180.0, 600.0)
STUDIO_GFPGAN_TONE_SIGMA_FACE = 0.06
STUDIO_GFPGAN_FEATHER = 0.06
#
# Skin: frequency separation on the MediaPipe skin mask (face + body skin classes, minus eyes,
# brows, lips and hair). Three bands: fine texture (pores, below STUDIO_FS_FINE_FACE) is kept;
# the middle band (spots, uneven texture, up to STUDIO_FS_MID_FACE) is reduced by
# STUDIO_FS_MID_REDUCE; the tone layer above it is evened (blotches) by a guided filter
# blended at STUDIO_FS_TONE_EVEN. Never all the way: skin keeps its texture (not plastic).
STUDIO_FS_FINE_FACE = 0.006
STUDIO_FS_MID_FACE = 0.03
STUDIO_FS_MID_REDUCE = 0.55
STUDIO_FS_TONE_EVEN = 0.5
STUDIO_FS_TONE_RADIUS_FACE = 0.06
STUDIO_FS_TONE_EPS = 0.0015
#
# Light. Curves: the face's median L* is brought up to STUDIO_FACE_L_TARGET (never down), by
# at most STUDIO_FACE_L_MAX_LIFT, with one smooth gamma curve on the whole person (tones keep
# their order). Portrait light: a soft pool of light on the face (Gaussian, STUDIO_KEY_SIZE_FACE
# face widths, centred on the face, slightly above the eyes), lifting L* by up to
# STUDIO_KEY_LIFT x L*. Face shadows: lifted by STUDIO_SHADOW_LIFT of the gap to the
# face's 75th-percentile light (large scale only).
STUDIO_FACE_L_TARGET = 66.0
STUDIO_FACE_L_MAX_LIFT = 12.0
STUDIO_KEY_SIZE_FACE = 0.9
STUDIO_KEY_LIFT = 0.08
STUDIO_SHADOW_LIFT = 0.45
STUDIO_BLACK_SHARE = 0.8            # share of the black-point move (STUDIO_BLACK_* above)
# Local contrast: CLAHE on L* (clip limit, tiles across the image), blended in at
# STUDIO_CLAHE_MIX on the person, x STUDIO_CLAHE_SKIN on skin.
STUDIO_CLAHE_CLIP = 1.6
STUDIO_CLAHE_TILES = 8
STUDIO_CLAHE_MIX = 0.45
STUDIO_CLAHE_SKIN = 0.35
STUDIO_CURVE_TOE_L = (8.0, 40.0)    # brightness curve fades in over this L* range (hair stays dark)
STUDIO_CLAHE_DARK_L = (20.0, 45.0)  # L* range over which CLAHE fades in (dark hair kept)
STUDIO_CLAHE_MAX_DL = 6.0          # most CLAHE may move L* (no grey streaks)
STUDIO_VIBRANCE = 0.15
# Eye whites: redness / yellowness removed (share), lightened by STUDIO_EYE_WHITE_LIFT x the
# gap to L* 90. Teeth (light pixels inside the inner lip line): yellow (b*) down to
# STUDIO_TEETH_B, L* lifted by STUDIO_TEETH_LIFT x the gap to 92.
STUDIO_EYE_WHITE = 0.6
STUDIO_EYE_WHITE_LIFT = 0.3
STUDIO_TEETH_B = 6.0
STUDIO_TEETH_LIFT = 0.25
# Sharpening at the end: unsharp mask on L* (sigma px, amount), half on skin, never within
# a few px of the outline.
STUDIO_SHARPEN_SIGMA = 1.0
STUDIO_SHARPEN_AMOUNT = 0.45
#
# Backdrop (generated, never a photo): a soft studio wall. Radial gradient from
# STUDIO_WALL_CENTRE (behind the head) to STUDIO_WALL_EDGE at STUDIO_WALL_RADIUS x the photo's
# diagonal, a gentle vignette (corners STUDIO_WALL_VIGNETTE darker), and fine noise.
STUDIO_WALL_CENTRE = (250, 250, 249)
STUDIO_WALL_EDGE = (222, 223, 224)
STUDIO_WALL_RADIUS = 0.62
STUDIO_WALL_VIGNETTE = 0.05
STUDIO_WALL_NOISE = 0.8             # 0-255 units, std
# Soft shadow behind the shoulders: the person's mask shifted down by STUDIO_SHADOW_DROP and
# blurred by STUDIO_SHADOW_BLUR (shares of the photo height), STUDIO_SHADOW_OPACITY at most,
# only below the chin (rising over STUDIO_SHADOW_RAMP_FACE face widths), never above it.
STUDIO_SHADOW_DROP = 0.012
STUDIO_SHADOW_BLUR = 0.035
STUDIO_SHADOW_OPACITY = 0.16
STUDIO_SHADOW_RAMP_FACE = 0.5
# Light wrap on the outer edge (hair and shoulders, not the face): the wall's light, width
# STUDIO_PWRAP_WIDTH_FACE, strength STUDIO_PWRAP_STRENGTH.
STUDIO_PWRAP_WIDTH_FACE = 0.02
STUDIO_PWRAP_STRENGTH = 0.22
# Grain: the photo's own grain (measured on the face, at the output size) is added to the
# wall and the edge band so the picture is one piece; at most STUDIO_GRAIN_MAX (0-1 units).
STUDIO_GRAIN_MAX = 0.02


def quality_for(overrides: dict[str, float] | None = None) -> dict[str, float]:
    """QUALITY with a document's overrides applied (keys are checked when rules load)."""
    return {**QUALITY, **(overrides or {})}
