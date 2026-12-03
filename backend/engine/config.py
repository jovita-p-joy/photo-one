"""All engine thresholds and tunable settings, in one place (CLAUDE.md rule 7).

Change values here and re-run `python eval/run_eval.py` to see the effect on accuracy.
"""
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parent / "models"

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
    "isnet-general-use": {
        "file": MODELS_DIR / "isnet-general-use.onnx",
        "mean": (0.5, 0.5, 0.5),
        "std": (1.0, 1.0, 1.0),
        "sigmoid": False,
    },
}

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
# Colour-spill fix (estimate_foreground) runs on the bounding box of the edge band plus this
# padding, shrunk so its long side is at most FG_MAX_SIDE px (speed; alpha stays full size).
FG_PAD_PX = 16
FG_MAX_SIDE = 1024
# Alpha values in this range are "uncertain" (neither clearly person nor background).
UNCERTAIN_LOW = 0.1
UNCERTAIN_HIGH = 0.9
# Share of the face area (landmark hull) that must be foreground for face_fully_foreground.
FACE_FG_MIN_FRAC = 0.99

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
