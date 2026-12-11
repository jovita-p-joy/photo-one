"""Demo studio mode, three steps: crop (the photo's own framing, 3:4, face centred), the
cut-out on white, the light finish. engine/studio.py, crop.studio_crop, pipeline (studio)."""
from pathlib import Path

import numpy as np
import pytest

from engine import config
from engine.crop import compute_crop, studio_crop
from engine.rules import load_rules
from engine.studio import light_contrast, studio_document

from tests.test_pipeline import _fake_measurement, _head, _output

RULES = load_rules()
FIXTURE = Path(__file__).parent / "fixtures" / "face_front.jpg"


# ------------------------------------------------------------ the studio document


@pytest.mark.parametrize("slug", sorted(RULES))
def test_studio_document_is_3x4_on_white_for_every_document(slug):
    doc = RULES[slug]
    s = studio_document(doc)
    assert s.slug == doc.slug
    for o in s.outputs:                          # 3:4 portrait, whatever the country
        w, h = o.pixel_size()
        assert w / h == pytest.approx(3 / 4, abs=0.005), o.id
    assert s.edits_allowed and s.background.target == "#FFFFFF"
    assert s.head.top == "hair" and s.head.eye_line_pct is None
    assert RULES[slug].head.top_margin_pct is None, "the real rule is not changed"


# ------------------------------------------------------------ 1. crop: the photo's own framing


def test_studio_crop_keeps_the_photo_framing_on_a_landscape_webcam_photo():
    """1920 x 1080: the box is as tall as the photo (never zoomed in) and 3:4, face centred."""
    out = _output(studio_document(RULES["in-passport"]), "digital")
    m = _fake_measurement(eye_y=480.0, eye_x=900.0, d=150.0, img=(1920, 1080))
    plan = studio_crop(m, _head(m, hair_above=180), out)
    x0, y0, x1, y1 = plan.box
    assert (y0, y1) == (0, 1080), "the photo's full height: head size is the photo's own"
    assert (x1 - x0) / (y1 - y0) == pytest.approx(3 / 4, abs=0.002)
    assert (plan.eye_x - x0) / (x1 - x0) == pytest.approx(0.5, abs=0.002), "face centred"
    assert not plan.padded and plan.angle_deg == 0.0
    assert plan.target_pct == pytest.approx((180 + 150) / 1080 * 100, abs=0.2)


def test_studio_crop_pads_white_when_the_face_is_near_a_side():
    out = _output(studio_document(RULES["in-passport"]), "digital")
    m = _fake_measurement(eye_y=480.0, eye_x=200.0, d=150.0, img=(1920, 1080))
    plan = studio_crop(m, _head(m, hair_above=180), out)
    assert plan.pad["left"] > 0 and plan.pad["top"] == plan.pad["bottom"] == 0
    x0, _, x1, _ = plan.box
    assert (plan.eye_x - x0) / (x1 - x0) == pytest.approx(0.5, abs=0.002)


def test_studio_crop_cuts_the_height_of_a_narrow_photo_keeping_space_above_the_hair():
    """A tall phone photo (9:16): full width, cut in height, STUDIO_TOP_MARGIN_PCT above the hair."""
    out = _output(studio_document(RULES["in-passport"]), "digital")
    m = _fake_measurement(eye_y=700.0, eye_x=540.0, d=200.0, img=(1080, 1920))
    plan = studio_crop(m, _head(m, hair_above=250), out)
    x0, y0, x1, y1 = plan.box
    assert (x0, x1) == (0, 1080) and y1 - y0 == 1440
    assert (plan.top_y - y0) / (y1 - y0) * 100 == pytest.approx(config.STUDIO_TOP_MARGIN_PCT, abs=0.2)
    assert not plan.padded


def test_country_rules_frame_exactly_as_before():
    """The document crop is untouched by studio mode."""
    doc = RULES["in-passport"]
    out = _output(doc)
    m = _fake_measurement()
    plan = compute_crop(m, _head(m, hair_above=130), doc, out)
    leftover = (plan.box[3] - plan.box[1]) - plan.head_px
    assert plan.top_y - plan.box[1] == pytest.approx(config.HEAD_TOP_MARGIN_SHARE * leftover, abs=1.0)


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


# ------------------------------------------------------------ 3. finish: light contrast


def test_light_contrast_on_the_person_only_white_stays_white():
    rgb = np.full((20, 20, 3), 255, np.uint8)
    rgb[5:15, 5:15] = 100
    rgb[5:10, 5:15] = 160                        # person: two tones (mean 130)
    alpha = np.zeros((20, 20), np.float32)
    alpha[5:15, 5:15] = 1.0
    out = light_contrast(rgb, alpha, 0.1)
    assert (out[alpha == 0] == 255).all(), "background untouched"
    assert out[6, 6, 0] == 163 and out[12, 12, 0] == 97, "tones pushed 10 % from the mean"
    assert (light_contrast(rgb, alpha, 0.0) == rgb).all()


# ------------------------------------------------------------ the whole studio path


@pytest.mark.skipif(not FIXTURE.exists(), reason="needs tests/fixtures/face_front.jpg")
def test_studio_pipeline_keeps_framing_on_white_with_only_studio_checks():
    from engine.image_io import load_image
    from engine.pipeline import analyse, process_document

    image = load_image(FIXTURE.read_bytes())
    res = process_document(analyse(image, studio=True), RULES["in-passport"], studio=config.STUDIO_LOOK)
    assert res.ok, [c.id for c in res.failures]
    for r in res.outputs:
        h, w = r.rgb.shape[:2]
        assert w / h == pytest.approx(3 / 4, abs=0.005)
        assert (r.rgb[:4, :4] >= 250).all(), "white background"
    plan = res.reports[0].plan
    box_h = plan["box"][3] - plan["box"][1]
    assert box_h == min(image.shape[0], round(image.shape[1] * 4 / 3)), "the photo's own framing"
    assert not any(c.id == "head_height_pct" for rep in res.reports for c in rep.checks)


def test_studio_mode_follows_the_demo_setting(monkeypatch):
    from app.config import get_settings
    from app.services.processing import studio_strength

    monkeypatch.setattr(get_settings(), "demo_studio", False)
    assert studio_strength() is None
    monkeypatch.setattr(get_settings(), "demo_studio", True)
    assert studio_strength() == config.STUDIO_LOOK
