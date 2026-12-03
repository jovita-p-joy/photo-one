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
# The kept region is grown by this many pixels before cutting the soft alpha, so the soft
# (semi-transparent) edge pixels just outside the 0.5 line survive.
KEEP_DILATE_PX = 3
# Gaussian blur on the final alpha, to soften a stair-stepped edge by about 1-2 px.
EDGE_FEATHER_SIGMA_PX = 1.0
# Half-width of the edge band, in pixels: the colour (spill) fix runs only here, and the
# "uncertain" share is measured here.
EDGE_BAND_PX = 6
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
# crown_estimate = eye_y - CROWN_K * (chin_y - eye_y). 1.0 = eyes halfway down the head.
CROWN_K = 1.0
# Confidence falls to 0 when hair top and crown estimate differ by this many eye-to-chin
# distances.
HEAD_DISAGREE_SCALE = 0.5
