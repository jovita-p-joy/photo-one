"""Demo studio mode (engine/studio.py): studio framing, retouch, neat hair, clean edge, app switch.

Synthetic tests always run; the retouch tests need tests/fixtures/face_front.jpg and the
models (real 478-point landmarks for the eye / brow / lip masks).
"""
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from engine import config
from engine.crop import CropPlan, compute_crop
from engine.rules import load_rules
from engine.face import Box, Point
from engine.studio import (LOWER_LID_LEFT, LOWER_LID_RIGHT, black_point, bright_face_scale, cast_shift,
                           clean_edge_colours, cool_glare_fix, feature_mask, neat_hair, retouch,
                           sclera_mask, skin_mask, strength_params, studio_document)

from tests.test_pipeline import _fake_measurement, _head, _output

RULES = load_rules()
FIXTURE = Path(__file__).parent / "fixtures" / "face_front.jpg"
needs_photo = pytest.mark.skipif(
    not (FIXTURE.exists() and config.FACE_LANDMARKER_MODEL.exists()
         and config.BG_MODELS[config.BG_MODEL]["file"].exists()),
    reason="Needs face_front.jpg (see fixtures/README.md) and the models",
)


# ------------------------------------------------------------ rules and framing (synthetic)


@pytest.mark.parametrize("slug", sorted(RULES))
def test_studio_document_keeps_outputs_and_sets_studio_framing(slug):
    doc = RULES[slug]
    s = studio_document(doc)
    assert s.slug == doc.slug and s.outputs == doc.outputs, "same files, same pixel sizes"
    assert s.edits_allowed and s.background.target == "#FFFFFF"
    lo, hi = config.STUDIO_HEAD_PCT
    assert s.head.target_pct == (lo + hi) / 2 and s.head.top == "hair"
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
    assert plan.head_px / box_h * 100 == pytest.approx(57.5, abs=0.3)
    assert (plan.top_y - y0) / box_h * 100 == pytest.approx(config.STUDIO_TOP_MARGIN_PCT, abs=0.3)
    assert (plan.eye_x - x0) / (x1 - x0) == pytest.approx(0.5, abs=0.005), "face centred"


def test_studio_crop_makes_head_larger_rather_than_white_below_a_short_photo():
    doc = studio_document(RULES["in-passport"])
    out = _output(doc, "digital")
    m = _fake_measurement(eye_y=500.0, img=(1600, 700))        # photo ends ~80 px under the chin
    plan = compute_crop(m, _head(m, hair_above=130), doc, out)
    pct = plan.head_px / (plan.box[3] - plan.box[1]) * 100
    assert 57.5 < pct <= config.STUDIO_HEAD_PCT_MAX + 0.3
    if pct < config.STUDIO_HEAD_PCT_MAX - 0.3:
        assert plan.pad["bottom"] <= config.CROP_EDGE_TOLERANCE_PX + 1, "no white strip below"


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


def test_unknown_strength_is_an_error():
    with pytest.raises(ValueError, match="unknown studio strength"):
        strength_params("extreme")


def test_every_strength_has_every_setting():
    keys = set(config.STUDIO_RETOUCH_STRENGTHS["medium"])
    assert config.STUDIO_RETOUCH in config.STUDIO_RETOUCH_STRENGTHS
    for name, p in config.STUDIO_RETOUCH_STRENGTHS.items():
        assert set(p) == keys, name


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


def test_bright_face_is_not_brightened():
    lo, hi = config.STUDIO_BRIGHT_FACE_L
    assert bright_face_scale(lo - 10) == 1.0 and bright_face_scale(hi + 5) == 0.0
    assert 0.0 < bright_face_scale((lo + hi) / 2) < 1.0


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


def test_cool_glare_fix_takes_blue_out_of_the_hair_only_under_a_cool_light():
    lab = np.zeros((2, 3, 3), np.float32)
    lab[..., 0] = [[80, 80, 30], [80, 80, 80]]         # highlights and one dark pixel
    lab[..., 2] = [[-25, 10, -25], [-25, -25, -25]]   # blue, warm, blue dark
    region = np.array([[1, 1, 1], [0, 0, 0]], np.float32)   # bottom row: not hair
    none = lab.copy()
    assert cool_glare_fix(none, region, 0.0) == 0.0 and np.array_equal(none, lab), "no cast: untouched"
    out = lab.copy()
    share = cool_glare_fix(out, region, config.STUDIO_CAST_MAX_DB)
    b = out[..., 2]
    assert share == pytest.approx(config.STUDIO_GLARE_FIX)
    assert b[0, 0] == pytest.approx(-25 * (1 - share)), "highlight: most of the blue out"
    dark_share = max(30 / config.STUDIO_GLARE_FULL_L, config.STUDIO_GLARE_DARK_SHARE)
    assert b[0, 2] == pytest.approx(-25 * (1 - share * dark_share)), "dark: less of it"
    assert b[0, 1] == 10, "warm pixels never move"
    assert (b[1] == -25).all(), "outside the hair region nothing changes"


def test_studio_strength_follows_the_demo_setting(monkeypatch):
    from app.config import get_settings
    from app.services.processing import studio_strength

    monkeypatch.setattr(get_settings(), "demo_studio", False)
    assert studio_strength() is None
    monkeypatch.setattr(get_settings(), "demo_studio", True)
    assert studio_strength() == config.STUDIO_RETOUCH


# ------------------------------------------------------------ retouch (real photo)


@pytest.fixture(scope="module")
def fx():
    from engine.image_io import load_image
    from engine.pipeline import analyse

    a = analyse(load_image(FIXTURE))
    return SimpleNamespace(analysis=a, face=a.face.face)


def _render(fx, studio):
    from engine.finish import finish_source

    an = fx.analysis
    out, rep = finish_source(an.image, an.bg.alpha, an.foreground, fx.face, an.bg.crop_box, "#FFFFFF", studio)
    return out, rep


def _hf(rgb: np.ndarray, mask: np.ndarray) -> float:
    """Fine detail: std of brightness minus its 1.5 px blur, inside mask."""
    y = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    return float((y - cv2.GaussianBlur(y, (0, 0), 1.5))[mask].std())


@needs_photo
def test_retouch_smooths_skin_more_with_strength_and_keeps_features_sharp(fx, monkeypatch):
    an = fx.analysis
    shape = an.image.shape[:2]
    feats = feature_mask(fx.face, shape, (0, 0), 1).astype(bool)
    eyes = (feature_mask(fx.face, shape, (0, 0), 0).astype(bool)
            & ~cv2.dilate(skin_mask(cv2.cvtColor(an.image.astype(np.float32) / 255, cv2.COLOR_RGB2LAB),
                                    an.bg.alpha, fx.face, (0, 0), feats.astype(np.uint8)) .astype(np.float32),
                          np.ones((3, 3))).astype(bool))
    lab = cv2.cvtColor(an.image.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    skin = skin_mask(lab, an.bg.alpha, fx.face, (0, 0), feats.astype(np.uint8)) > 0.8
    assert skin.sum() > 2000 and eyes.sum() > 100
    base, _ = _render(fx, None)
    # Each strength against itself with smoothing off: the tone steps (black point, contrast)
    # add local contrast of their own, so the unretouched file is not the reference.
    kept = []
    for s in ("light", "medium", "strong"):
        out, rep = _render(fx, s)
        # Eyes, brows and lips are never smoothed: their fine detail stays (clarity may add).
        assert _hf(out, eyes) >= 0.9 * _hf(base, eyes), s
        assert rep.studio["strength"] == s
        no_smooth = {**config.STUDIO_RETOUCH_STRENGTHS[s], "smooth": 0.0}
        monkeypatch.setitem(config.STUDIO_RETOUCH_STRENGTHS, s, no_smooth)
        ref, _ = _render(fx, s)
        monkeypatch.undo()
        kept.append(_hf(out, skin) / _hf(ref, skin))
    assert 1.0 > kept[0] > kept[1] > kept[2], f"share of skin detail kept {kept}"
    assert kept[2] > 0.25, "some texture is kept: not plastic"


@needs_photo
def test_retouch_does_not_lighten_the_complexion_beyond_the_cap(fx):
    an = fx.analysis
    lab0 = cv2.cvtColor(_render(fx, None)[0].astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    feats = feature_mask(fx.face, an.image.shape[:2], (0, 0), 2)
    skin = skin_mask(lab0, an.bg.alpha, fx.face, (0, 0), feats) > 0.8
    for s in ("light", "medium", "strong"):
        lab = cv2.cvtColor(_render(fx, s)[0].astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
        dl = float(np.median(lab[..., 0][skin] - lab0[..., 0][skin]))
        # The cap is on the light steps; contrast afterwards may move skin by a little more.
        assert dl <= strength_params(s)["max_skin_dL"] + 2.0, (s, dl)


@needs_photo
def test_under_eye_lift_is_never_brighter_than_the_cheek(fx):
    from engine.studio import _poly, _pts
    an = fx.analysis
    shape = an.image.shape[:2]
    base, _ = _render(fx, None)
    out, rep = _render(fx, "medium")
    L = cv2.cvtColor(out.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)[..., 0]
    fw = float(fx.face.box.width)
    depth = config.STUDIO_UNDER_EYE_DEPTH_FACE * fw
    for lid in (LOWER_LID_RIGHT, LOWER_LID_LEFT):
        pts = _pts(fx.face, lid, (0, 0))
        band = _poly(shape, np.vstack([pts + [0, 0.3 * depth], (pts + [0, depth])[::-1]])).astype(bool)
        cheek = _poly(shape, np.vstack([pts + [0, 1.4 * depth], (pts + [0, 2.2 * depth])[::-1]])).astype(bool)
        assert np.median(L[band]) <= np.median(L[cheek]) + 1.0
    assert rep.studio["under_eye_lift_L"] < 15


@needs_photo
def test_retouch_cleans_eye_whites_and_keeps_the_background_pure_white(fx):
    an = fx.analysis
    base, _ = _render(fx, None)
    out, _ = _render(fx, "strong")
    lab0 = cv2.cvtColor(base.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    lab1 = cv2.cvtColor(out.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    sclera = sclera_mask(lab0, fx.face, base.shape[:2], (0, 0)) > 0.5
    if sclera.sum() >= 20:
        chroma = lambda lab: float(np.hypot(lab[..., 1], lab[..., 2])[sclera].mean())  # noqa: E731
        assert chroma(lab1) < chroma(lab0), "less red / yellow in the eye whites"
    far = cv2.erode((an.bg.alpha == 0).astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
    assert (out[far] == 255).all(), "background stays exactly #FFFFFF"


@needs_photo
def test_process_document_in_studio_mode_frames_and_reports(fx):
    from engine.pipeline import process_document

    res = process_document(fx.analysis, RULES["in-passport"], studio="medium")
    digital = next(r for r in res.reports if r.kind == "digital")
    assert config.STUDIO_HEAD_PCT[0] - 0.5 <= digital.measured["head_pct"] <= config.STUDIO_HEAD_PCT_MAX + 0.5
    assert res.report()["studio"] == "medium" and res.finish["studio"]["strength"] == "medium"
    normal = process_document(fx.analysis, RULES["in-passport"])
    assert normal.report()["studio"] is None and (normal.finish or {}).get("studio") is None


def _cool(fg: np.ndarray, k: float = 1.0) -> np.ndarray:
    """The photo under a cool / blue light: less red, more blue (linear-ish gains)."""
    return np.clip(fg * np.array([1 - 0.10 * k, 1.0, 1 + 0.14 * k], np.float32), 0.0, 1.0)


def _skin_eyes(fx, fg):
    an = fx.analysis
    lab = cv2.cvtColor(fg.astype(np.float32), cv2.COLOR_RGB2LAB)
    feats = feature_mask(fx.face, fg.shape[:2], (0, 0), 2)
    return lab, skin_mask(lab, an.bg.alpha, fx.face, (0, 0), feats) > 0.8, \
        sclera_mask(lab, fx.face, fg.shape[:2], (0, 0)) > 0.5


@needs_photo
def test_retouch_warms_a_cool_cast_and_keeps_eye_whites_clean(fx):
    an = fx.analysis
    fg = _cool(an.foreground.astype(np.float32))
    lab0, skin, sclera = _skin_eyes(fx, fg)
    out, rep = retouch(fg, an.bg.alpha, fx.face, (0, 0), "medium")
    lab1 = cv2.cvtColor(out, cv2.COLOR_RGB2LAB)
    assert rep["cast_db"] > 0
    b0, b1 = float(np.median(lab0[..., 2][skin])), float(np.median(lab1[..., 2][skin]))
    assert b1 > b0 + 0.6 * rep["cast_db"], "skin warmer"
    if sclera.sum() >= 20:
        assert float(np.median(lab1[..., 2][sclera])) >= config.STUDIO_EYE_WHITE_B - 2.0, "eye whites not blue"


@needs_photo
def test_retouch_does_not_brighten_an_already_bright_face(fx):
    an = fx.analysis
    lab = cv2.cvtColor(an.foreground.astype(np.float32), cv2.COLOR_RGB2LAB)
    _, skin, _ = _skin_eyes(fx, an.foreground.astype(np.float32))
    # Lift the whole person so the face sits at L* ~ 75 (brighter than STUDIO_BRIGHT_FACE_L).
    lab[..., 0] = np.clip(lab[..., 0] + (75.0 - float(np.median(lab[..., 0][skin]))), 0, 100)
    bright = np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0.0, 1.0)
    lab0 = cv2.cvtColor(bright, cv2.COLOR_RGB2LAB)
    out, rep = retouch(bright, an.bg.alpha, fx.face, (0, 0), "strong")
    lab1 = cv2.cvtColor(out, cv2.COLOR_RGB2LAB)
    assert rep["bright_lift_scale"] == 0.0
    assert float(np.median(lab1[..., 0][skin] - lab0[..., 0][skin])) <= 1.0, "not washed out"

