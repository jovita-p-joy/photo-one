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
