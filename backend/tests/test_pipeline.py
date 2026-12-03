"""Tests for part 4: crop.py, export.py, sheet.py, pipeline.py (and the CLI's process command).

Two groups:
- Synthetic (always run): a fake face / generated images test the crop maths, the JPEG size
  search, DPI tags and the print-sheet layout without any model.
- Real photo (needs tests/fixtures/face_front.jpg + the models): the whole pipeline for all
  9 documents. The photo is analysed ONCE (face + background, ~3 s); each document then only
  crops, exports and verifies.
"""
import io
import math
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PIL import Image

from engine import config
from engine.crop import MOVE_BACK_MESSAGES, CropFailure, CropPlan, apply_crop, compute_crop
from engine.face import Box, Point
from engine.head import HeadTop
from engine.rules import load_rules

FIXTURE = Path(__file__).parent / "fixtures" / "face_front.jpg"
RULES = load_rules()


# ------------------------------------------------------------ helpers


def _fake_measurement(eye_y=400.0, eye_x=480.0, d=120.0, roll=0.0, img=(960, 1280)):
    """A FaceMeasurement-like object with what crop.py reads: eyes, chin, roll, image size.

    roll (degrees, face.py's sign: + = face turned counter-clockwise) tilts the face about
    the eye midpoint; d is the eye-to-chin distance along the face's axis.
    """
    t = math.radians(roll)
    across = np.array([math.cos(t), -math.sin(t)])     # image-right eye direction (y down)
    up = np.array([across[1], -across[0]])
    eyes = np.array([eye_x, eye_y])
    left, right = eyes + 40 * across, eyes - 40 * across
    chin = eyes - d * up
    kp = SimpleNamespace(
        left_eye=Point(*left), right_eye=Point(*right), chin=Point(*chin),
        left_face_edge=Point(*(eyes + 70 * across)), right_face_edge=Point(*(eyes - 70 * across)),
    )
    face = SimpleNamespace(key_points=kp, pose=SimpleNamespace(roll=roll),
                           box=Box(eye_x - 70, eye_y - 100, 140, 100 + d))
    return SimpleNamespace(face=face, image_width=img[0], image_height=img[1])


def _head(m, hair_above=None):
    """HeadTop for the fake face: crown at eyes - d (CROWN_K = 1 assumed by the numbers),
    hair top `hair_above` px above the eyes if given."""
    kp = m.face.key_points
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2
    d = kp.chin.y - eye_y
    crown = eye_y - config.CROWN_K * d
    if hair_above is None:
        return HeadTop(None, kp.chin.x, crown, crown, "crown_estimate", 0.0, False, None)
    hair = int(round(eye_y - hair_above))
    return HeadTop(hair, kp.chin.x, crown, float(hair), "hair_top", 0.9, False, float(hair_above))


def _doc(slug, **update):
    """A document from the real rules, optionally with fields changed (not re-validated)."""
    return RULES[slug].model_copy(update=update)


def _output(doc, kind="print"):
    return next(o for o in doc.outputs if o.kind == kind)


# ------------------------------------------------------------ crop (synthetic)


@pytest.mark.parametrize("slug", ["eu-schengen-visa", "ca-passport", "in-passport"])
def test_crop_puts_head_at_middle_of_range_and_centres_eyes(slug):
    doc = _doc(slug)
    out = _output(doc)
    m = _fake_measurement()
    plan = compute_crop(m, _head(m, hair_above=130), doc, out)
    assert isinstance(plan, CropPlan) and not plan.padded
    w, h = out.pixel_size()
    x0, y0, x1, y1 = plan.box
    lo, hi = doc.head.height_pct
    # Head share of the box height (rounding of the box: well under 0.5 %).
    assert plan.head_px / (y1 - y0) * 100 == pytest.approx((lo + hi) / 2, abs=0.3)
    assert (x1 - x0) / (y1 - y0) == pytest.approx(w / h, abs=0.005)
    assert (plan.eye_x - x0) / (x1 - x0) == pytest.approx(0.5, abs=0.005)
    leftover = (y1 - y0) - plan.head_px
    assert plan.top_y - y0 == pytest.approx(config.HEAD_TOP_MARGIN_SHARE * leftover, abs=1.0)


def test_crop_uses_hair_or_crown_as_the_rules_say():
    m = _fake_measurement()
    head = _head(m, hair_above=150)          # hair top 30 px above the crown (eyes - 120)
    hair_doc, crown_doc = _doc("in-passport"), _doc("eu-schengen-visa")
    assert compute_crop(m, head, hair_doc, _output(hair_doc)).top_y == pytest.approx(400 - 150)
    assert compute_crop(m, head, crown_doc, _output(crown_doc)).top_y == pytest.approx(400 - 120)


def test_no_edits_and_no_space_above_refuses_with_clear_message():
    doc = _doc("gb-passport")                # edits_allowed: false
    m = _fake_measurement(eye_y=130)         # crown at y = 10: no room above the head
    result = compute_crop(m, _head(m), doc, _output(doc))
    assert isinstance(result, CropFailure)
    top = [c for c in result.checks if c.id == "crop_space_top"]
    assert top and not top[0].passed and top[0].value > 0
    assert top[0].message_for_user == MOVE_BACK_MESSAGES["top"]
    assert "space above your head" in top[0].message_for_user


def test_edits_allowed_pads_with_background_colour():
    doc = _doc("eu-schengen-visa")           # edits allowed, target white
    m = _fake_measurement(eye_y=130)
    plan = compute_crop(m, _head(m), doc, _output(doc))
    assert isinstance(plan, CropPlan) and plan.pad["top"] > 0
    image = np.full((1280, 960, 3), 50, np.uint8)
    cut = apply_crop(image, plan, pad_value=(255, 255, 255))
    assert (cut[0] == 255).all()                       # padded row: background colour
    assert (cut[-1] == 50).all()                       # photo rows: the photo


def test_small_overhang_within_tolerance_is_shifted_not_padded():
    doc = _doc("gb-passport")
    m = _fake_measurement()
    plan = compute_crop(m, _head(m), doc, _output(doc))
    # Move the photo's top edge to just inside the planned box (overhang < tolerance).
    y0 = plan.box[1]
    shifted = _fake_measurement(eye_y=400 - y0 - 0.4)
    assert isinstance(compute_crop(shifted, _head(shifted), doc, _output(doc)), CropPlan)


def test_crop_without_rotation_copies_exact_pixels():
    doc = _doc("gb-passport")
    m = _fake_measurement(roll=6.0)          # tilted, but no edits allowed -> no rotation
    plan = compute_crop(m, _head(m), doc, _output(doc))
    assert plan.angle_deg == 0.0
    rng = np.random.default_rng(0)
    image = rng.integers(0, 256, (1280, 960, 3), dtype=np.uint8)
    x0, y0, x1, y1 = plan.box
    assert np.array_equal(apply_crop(image, plan), image[y0:y1, x0:x1])


@pytest.mark.parametrize("roll", [8.0, -8.0])
def test_straighten_only_when_edits_allowed_and_eyes_end_up_level(roll):
    m = _fake_measurement(roll=roll)
    edit_doc = _doc("eu-schengen-visa")
    plan = compute_crop(m, _head(m), edit_doc, _output(edit_doc))
    assert plan.angle_deg == pytest.approx(-roll)
    # Map both eyes through the same transform apply_crop uses: they must be level.
    rot = cv2.getRotationMatrix2D(plan.center, plan.angle_deg, 1.0)
    kp = m.face.key_points
    ys = [(rot @ np.array([p.x, p.y, 1.0]))[1] for p in (kp.left_eye, kp.right_eye)]
    assert ys[0] == pytest.approx(ys[1], abs=1e-6)
    # Head height in the straightened frame = the along-axis height (crown K*d + d).
    assert plan.head_px == pytest.approx((config.CROWN_K + 1) * 120, abs=1e-6)

    no_edit = _doc("eu-schengen-visa", edits_allowed=False)
    assert compute_crop(m, _head(m), no_edit, _output(no_edit)).angle_deg == 0.0


def test_tiny_roll_is_not_straightened():
    m = _fake_measurement(roll=config.STRAIGHTEN_MIN_DEG / 2)
    doc = _doc("eu-schengen-visa")
    assert compute_crop(m, _head(m), doc, _output(doc)).angle_deg == 0.0


def test_rotated_crop_puts_eye_midpoint_at_box_centre():
    m = _fake_measurement(roll=10.0)
    doc = _doc("ae-visa")
    plan = compute_crop(m, _head(m, hair_above=140), doc, _output(doc))
    # Draw a dot at the eye midpoint, crop, and find it again.
    image = np.zeros((1280, 960), np.float32)
    cv2.circle(image, (480, 400), 4, 1.0, -1)
    cut = apply_crop(image, plan, interpolation=cv2.INTER_LINEAR)
    ys, xs = np.nonzero(cut > 0.5)
    assert xs.mean() / cut.shape[1] == pytest.approx(0.5, abs=0.01)
    assert ys.mean() == pytest.approx(400 - plan.box[1], abs=1.0)


def test_crop_false_output_is_rejected():
    doc = _doc("gb-passport")
    m = _fake_measurement()
    with pytest.raises(ValueError, match="crop: false"):
        compute_crop(m, _head(m), doc, _output(doc, "digital"))
