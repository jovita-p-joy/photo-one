"""Demo studio mode: the studio document and the light contrast step.

A DEMO look for showing the app, NOT for official documents. Used only when the API runs
with DEMO_STUDIO set. Three steps (engine/pipeline.py process_document with studio set):
  1. crop: the photo's own framing, face centred, 3:4 (crop.studio_crop)
  2. background: the normal cut-out onto white (studio_document sets the white target)
  3. finish: the normal light finish (engine/finish.py) plus light_contrast
All numbers: STUDIO_* in engine/config.py.
"""
from __future__ import annotations

import numpy as np

from engine import config
from engine.rules import Document


def studio_document(doc: Document) -> Document:
    """`doc` for demo studio mode: same slug and quality settings; 3:4 outputs
    (STUDIO_OUTPUTS); the person cut out onto white; edits allowed. The crop is
    crop.studio_crop (the photo's own framing), so the head size here is not a rule: the
    head top is the hair (for the measurements), and any head % is accepted."""
    data = doc.model_dump()
    data["edits_allowed"] = True
    data["background"] = {"target": config.STUDIO_BACKGROUND, "accepted": ["white"],
                          "require_contrast_with_subject": False}
    data["head"] = {"top": "hair", "height_pct": (1.0, 99.0), "height_mm": None,
                    "allow_hair_crop": False, "eye_line_pct": None}
    data["outputs"] = [dict(o) for o in config.STUDIO_OUTPUTS]
    return Document.model_validate(data)


def light_contrast(rgb: np.ndarray, alpha: np.ndarray, amount: float) -> np.ndarray:
    """A little more contrast on the person only (RGB uint8 on the new background; alpha 0-1,
    same size): each colour is pushed away from the person's mean brightness by `amount`
    (0.08 = 8 %), weighted by alpha, so the white background stays exactly white."""
    if amount <= 0:
        return rgb
    x = rgb.astype(np.float32)
    a = np.clip(alpha.astype(np.float32), 0.0, 1.0)[..., None]
    person = alpha > 0.5
    if not person.any():
        return rgb
    mid = float(x[person].mean())
    out = x + a * (amount * (x - mid))
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)
