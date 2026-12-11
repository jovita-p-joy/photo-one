"""Demo studio mode (engine/studio.py): studio framing, masks, neat hair, tone helpers, app
switch. The portrait itself (AI restore, retouch, looks, wall) is tested in test_portrait.py.
"""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from engine import config
from engine.crop import CropPlan, compute_crop
from engine.rules import load_rules
from engine.face import Box, Point
from engine.studio import black_point, cast_shift, clean_edge_colours, neat_hair, studio_document

from tests.test_pipeline import _fake_measurement, _head, _output

RULES = load_rules()


# ------------------------------------------------------------ rules and framing (synthetic)


@pytest.mark.parametrize("slug", sorted(RULES))
def test_studio_document_keeps_outputs_and_sets_studio_framing(slug):
    doc = RULES[slug]
    s = studio_document(doc)
    assert s.slug == doc.slug
    assert [o.model_dump() for o in s.outputs] == [o.model_dump() for o in studio_document(RULES["in-passport"]).outputs]
    for o in s.outputs:                          # 3:4 portrait, whatever the country
        w, h = o.pixel_size()
        assert w / h == pytest.approx(3 / 4, abs=0.005), o.id
    assert s.edits_allowed and s.background.target == "#FFFFFF"
    assert s.head.target_pct == config.STUDIO_HEAD_PCT and s.head.top == "hair"
    assert s.head.height_pct == (config.STUDIO_HEAD_PCT - 1, config.STUDIO_HEAD_PCT + 1)
    assert s.head.top_margin_pct == config.STUDIO_TOP_MARGIN_PCT
    assert s.head.eye_line_pct is None
    assert RULES[slug].head.top_margin_pct is None, "the real rule is not changed"


def test_studio_crop_head_share_and_space_above_on_a_tall_photo():
    doc = studio_document(RULES["in-passport"])
    out = _output(doc, "digital")
    m = _fake_measurement(eye_y=300.0, img=(1600, 2400))       # lots of photo below the chin
    plan = compute_crop(m, _head(m, hair_above=130), doc, out)
    assert isinstance(plan, CropPlan) and not plan.padded
    x0, y0, x1, y1 = plan.box
    box_h = y1 - y0
    assert plan.head_px / box_h * 100 == pytest.approx(config.STUDIO_HEAD_PCT, abs=0.3)
    assert (plan.top_y - y0) / box_h * 100 == pytest.approx(config.STUDIO_TOP_MARGIN_PCT, abs=0.3)
    assert (plan.eye_x - x0) / (x1 - x0) == pytest.approx(0.5, abs=0.005), "face centred"


def test_studio_crop_never_zooms_in_below_a_short_photo_it_moves_up():
    """A photo that ends too soon below the chin: the head stays at STUDIO_HEAD_PCT (never
    zoomed in), the frame moves up (more space above the hair) and ends where the photo does."""
    doc = studio_document(RULES["in-passport"])
    out = _output(doc, "digital")
    m = _fake_measurement(eye_y=500.0, img=(1600, 700))        # photo ends ~80 px under the chin
    plan = compute_crop(m, _head(m, hair_above=130), doc, out)
    box_h = plan.box[3] - plan.box[1]
    assert plan.head_px / box_h * 100 == pytest.approx(config.STUDIO_HEAD_PCT, abs=0.3)
    assert plan.pad["bottom"] <= config.CROP_EDGE_TOLERANCE_PX + 1, "no smeared strip below"
    assert (plan.top_y - plan.box[1]) / box_h * 100 > config.STUDIO_TOP_MARGIN_PCT


def test_country_rules_frame_exactly_as_before():
    """Studio fields are null in every country rule: the normal crop is unchanged."""
    doc = RULES["in-passport"]
    out = _output(doc)
    m = _fake_measurement()
    plan = compute_crop(m, _head(m, hair_above=130), doc, out)
    leftover = (plan.box[3] - plan.box[1]) - plan.head_px
    assert plan.top_y - plan.box[1] == pytest.approx(config.HEAD_TOP_MARGIN_SHARE * leftover, abs=1.0)


def test_edge_colours_come_from_inside_not_the_old_wall():
    a = np.zeros((60, 60), np.float32)
    a[:, :30] = 1.0
    a[:, 30:34] = [0.8, 0.5, 0.3, 0.1]                      # soft edge
    fg = np.zeros((60, 60, 3), np.float32)
    fg[:, :30] = (0.1, 0.08, 0.07)                          # dark hair
    fg[:, 30:34] = (0.7, 0.7, 0.7)                          # grey from the old wall
    out = clean_edge_colours(fg, a, fw=100)
    assert out[30, 32].max() < 0.25, "grey fringe replaced by the hair colour"
    assert np.allclose(out[:, :29], fg[:, :29]), "solid pixels unchanged"


# A synthetic head: face (skin ellipse), dark hair around and below it, a white shirt.
SH, SW = 400, 400


def _studio_face():
    t = np.linspace(0, 2 * np.pi, 60, endpoint=False)
    pts = [(200 + 60 * np.cos(a), 170 + 80 * np.sin(a), 0.0) for a in t]
    kp = SimpleNamespace(left_eye=Point(225, 150), right_eye=Point(175, 150), chin=Point(200, 250))
    return SimpleNamespace(box=Box(140, 90, 120, 160), landmarks=pts, key_points=kp)


def _studio_scene():
    wall, hair, skin, shirt = (0.86, 0.86, 0.85), (0.08, 0.06, 0.05), (0.75, 0.55, 0.45), (0.92, 0.92, 0.91)
    a = np.zeros((SH, SW), np.float32)
    img = np.empty((SH, SW, 3), np.float32)
    img[:] = wall
    cv2.ellipse(a, (200, 200), (120, 150), 0, 0, 360, 1.0, -1)       # hair mass
    img[a > 0] = hair
    # 1. a loop of curls showing the wall, kept by the model (alpha 1), with a 2 px strand
    #    between it and the real background on the left
    loop = np.zeros((SH, SW), bool)
    loop[230:300, 84:120] = True
    img[loop] = wall
    # 2. small see-through holes between curls (alpha 0 inside the hair)
    a[120:126, 110:116] = 0.0
    img[120:126, 110:116] = wall
    # 3. face (skin)
    face_m = np.zeros((SH, SW), np.uint8)
    cv2.ellipse(face_m, (200, 170), (60, 80), 0, 0, 360, 1, -1)
    img[face_m > 0] = skin
    # 4. white shirt at the bottom, touching the wall, bordered by skin and the wall
    a[340:, 60:340] = 1.0
    img[340:, 60:340] = shirt
    img[330:340, 170:230] = skin                                       # neck
    a[330:340, 170:230] = 1.0
    return img, a, loop, face_m.astype(bool)


def test_neat_hair_removes_the_old_wall_in_the_curls_but_not_a_white_shirt():
    img, a, loop, face_m = _studio_scene()
    fg, out, rep = neat_hair(img, img.copy(), a, _studio_face(), (0, 0))
    inner = loop.copy()
    inner[:, :88] = False                       # the loop, away from its edge (soft edge there)
    assert out[inner].max() < 0.5, "old wall in the curls became background"
    assert out[350:, 70:330].min() > 0.95, "the white shirt is untouched"
    assert rep["glint_px"] > 0


def test_neat_hair_fills_small_gaps_and_never_touches_the_face():
    img, a, loop, face_m = _studio_scene()
    fg, out, rep = neat_hair(img, img.copy(), a, _studio_face(), (0, 0))
    assert out[121:125, 111:115].min() > 0.9, "small see-through gap between curls filled"
    assert fg[121:125, 111:115].max() < 0.3, "...with the hair colour, not the wall"
    core = cv2.erode(face_m.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    assert np.array_equal(out[core], a[core]) and np.allclose(fg[core], img[core])


# ------------------------------------------------------------ app switch


def test_normal_crop_always_leaves_headroom_above_the_hair(monkeypatch):
    """Whatever the margin split gives, at least CROP_MIN_HEADROOM_PCT stays above the hair."""
    doc = RULES["in-passport"]
    out = _output(doc)
    m = _fake_measurement()
    monkeypatch.setattr(config, "CROP_MIN_HEADROOM_PCT", 20.0)     # more than the split's ~10 %
    plan = compute_crop(m, _head(m, hair_above=130), doc, out)
    box_h = plan.box[3] - plan.box[1]
    assert (plan.top_y - plan.box[1]) / box_h * 100 == pytest.approx(20.0, abs=0.5)
    assert plan.box[3] > plan.chin_y, "the chin is still in"


# ------------------------------------------------------------ studio tone (synthetic)


def test_cast_shift_warms_cool_skin_only():
    assert cast_shift(12.0, 15.0) == 0.0, "warm skin: nothing to do"
    want = max(config.STUDIO_SKIN_MIN_B, config.STUDIO_SKIN_B_PER_A * 8.4)
    assert cast_shift(8.4, 2.2) == pytest.approx(want - 2.2)       # the evening phone photo
    assert cast_shift(10.0, -20.0) == config.STUDIO_CAST_MAX_DB, "capped"


def test_black_point_deepens_darks_keeps_order_and_spares_skin():
    L = np.tile(np.linspace(25.0, 90.0, 200, dtype=np.float32), (4, 1))
    person = np.ones_like(L)
    out, d = black_point(L, person, np.zeros_like(L), 1.0)
    assert d > 0 and out.min() < L.min() - 0.9 * d
    assert (np.diff(out[0]) > 0).all(), "tones never swap order"
    above = L[0] > np.percentile(L, config.STUDIO_BLACK_PERCENTILE) + config.STUDIO_BLACK_PIVOT_DL
    assert np.allclose(out[0, above], L[0, above]), "no change from the pivot up"
    on_skin, _ = black_point(L, person, np.ones_like(L), 1.0)
    assert (L - on_skin).max() == pytest.approx(config.STUDIO_BLACK_SKIN_SHARE * (L - out).max(), rel=0.01)
    deep, d0 = black_point(L - 20.0, person, np.zeros_like(L), 1.0)
    assert d0 == 0.0, "already has a real black: nothing to do"


def test_studio_look_follows_the_demo_setting(monkeypatch):
    from app.config import get_settings
    from app.services.processing import studio_strength

    monkeypatch.setattr(get_settings(), "demo_studio", False)
    assert studio_strength() is None
    monkeypatch.setattr(get_settings(), "demo_studio", True)
    assert studio_strength() == config.STUDIO_LOOK



def test_portrait_alpha_a_hair_over_one_never_turns_black():
    """A float32 blur of a 0/1 mask (neat_hair) gives alpha 1.0000001; the grain step's
    (1 - alpha) ** 0.5 then gave NaN, which came out as flat black hair and neck."""
    from engine.portrait import Prepared, finish_portrait

    person = np.full((SH, SW, 3), 0.6, np.float32)
    alpha = np.zeros((SH, SW), np.float32)
    alpha[60:, 80:320] = np.float32(1.0000001)
    p = Prepared(person, alpha, np.zeros((SH, SW), np.float32), _studio_face(), 0.01, {})
    out = finish_portrait(p, config.STUDIO_LOOK)
    assert out[100:, 120:280].min() > 60, "the person is not black"
