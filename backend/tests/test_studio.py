"""Demo studio mode (engine/studio.py): studio framing, retouch, crisp edge, app switch.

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
from engine.studio import (EYE_LEFT, EYE_RIGHT, crisp_alpha, feature_mask, sclera_mask, skin_mask,
                           strength_params, studio_document)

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


def test_crisp_alpha_keeps_solid_areas_and_removes_faint_fringe():
    a = np.array([0.0, 0.1, 0.3, 0.5, 0.7, 1.0], np.float32)
    c = crisp_alpha(a)
    assert c[0] == 0.0 and c[-1] == 1.0 and c[3] == pytest.approx(0.5)
    assert c[1] == 0.0 and c[2] < 0.3 and c[4] > 0.7


def test_unknown_strength_is_an_error():
    with pytest.raises(ValueError, match="unknown studio strength"):
        strength_params("extreme")


def test_every_strength_has_every_setting():
    keys = set(config.STUDIO_RETOUCH_STRENGTHS["medium"])
    assert config.STUDIO_RETOUCH in config.STUDIO_RETOUCH_STRENGTHS
    for name, p in config.STUDIO_RETOUCH_STRENGTHS.items():
        assert set(p) == keys, name


# ------------------------------------------------------------ app switch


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
def test_retouch_smooths_skin_more_with_strength_and_keeps_features_sharp(fx):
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
    skin_hf = [_hf(base, skin)]
    for s in ("light", "medium", "strong"):
        out, rep = _render(fx, s)
        skin_hf.append(_hf(out, skin))
        # Eyes, brows and lips are never smoothed: their fine detail stays (clarity may add).
        assert _hf(out, eyes) >= 0.9 * _hf(base, eyes), s
        assert rep.studio["strength"] == s
    assert skin_hf[0] > skin_hf[1] > skin_hf[2] > skin_hf[3], f"skin detail {skin_hf}"
    assert skin_hf[3] > 0.25 * skin_hf[0], "some texture is kept: not plastic"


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
