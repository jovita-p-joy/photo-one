"""Studio portrait (engine/portrait.py): looks, wall, tone curve, skin smoothing, mask clean-up,
geometry, studio checks. Synthetic tests always run; the AI-model and real-photo tests skip
when the models (scripts/download_models.py --studio) or tests/fixtures/face_front.jpg are missing.
"""
from pathlib import Path

import cv2
import numpy as np
import pytest

from engine import config
from engine.checks import Check
from engine.crop import CropPlan
from engine.pipeline import studio_checks
from engine.portrait import (LOOKS, apply_look, apply_lut, backdrop, cut_out, drop_islands, esrgan,
                             face_curve, frequency_smooth, look_lut, model_path, plan_matrix)
from engine.rules import load_rules

FIXTURE = Path(__file__).parent / "fixtures" / "face_front.jpg"
needs_esrgan = pytest.mark.skipif(not model_path("real_esrgan_x2.onnx").exists(), reason="Real-ESRGAN not downloaded")
needs_photo = pytest.mark.skipif(
    not (FIXTURE.exists() and config.FACE_LANDMARKER_MODEL.exists()
         and config.BG_MODELS[config.BG_MODEL]["file"].exists()),
    reason="Needs face_front.jpg (see fixtures/README.md) and the models",
)


# ------------------------------------------------------------ looks (3D LUT)


@pytest.mark.parametrize("name", sorted(LOOKS))
def test_every_look_keeps_tones_in_order_and_greys_nearly_grey(name):
    lut = look_lut(name)
    n = config.STUDIO_LUT_SIZE
    assert lut.shape == (n, n, n, 3)
    ramp = np.linspace(0.0, 1.0, 64, dtype=np.float32)
    grey = apply_lut(np.repeat(ramp[:, None], 3, 1)[None], lut)[0]
    lum = grey.mean(axis=1)
    assert (np.diff(lum) >= -1e-4).all(), "a darker grey never comes out brighter"
    assert np.abs(grey - grey.mean(axis=1, keepdims=True)).max() < 0.06, "no strong colour cast"


def test_apply_look_matches_the_lut_to_one_level():
    rng = np.random.default_rng(3)
    img = rng.random((40, 50, 3), dtype=np.float32)
    q = np.rint(img * 255) / 255
    direct = apply_lut(q, look_lut("warm"))
    assert np.abs(apply_look(img, "warm") - direct).max() < 1.5 / 255


def test_unknown_look_is_an_error():
    with pytest.raises(ValueError, match="unknown studio look"):
        look_lut("sepia")


def test_default_look_exists():
    assert config.STUDIO_LOOK in LOOKS


# ------------------------------------------------------------ wall


def test_backdrop_is_a_soft_light_wall_brightest_behind_the_head():
    wall = backdrop((350, 450), (175.0, 150.0))
    lum = wall.mean(axis=2)
    assert lum.min() > 0.8, "light grey at most, never dark"
    assert lum[150, 175] > lum[440, 5] + 0.03, "brighter behind the head than in the corner"
    assert lum.max() < 1.0, "not flat paper white"
    small = cv2.GaussianBlur(lum, (0, 0), 3)
    assert np.abs(np.diff(small, axis=0)).max() < 0.01, "a smooth gradient (no bands)"


# ------------------------------------------------------------ tone curve


def test_face_curve_brings_the_face_to_the_target_and_keeps_blacks():
    L = np.linspace(0.0, 100.0, 201, dtype=np.float32)
    out, new = face_curve(L, 50.0)
    assert new == pytest.approx(min(config.STUDIO_FACE_L_TARGET, 50.0 + config.STUDIO_FACE_L_MAX_LIFT))
    assert np.interp(50.0, L, out) == pytest.approx(new, abs=0.5)
    assert (np.diff(out) > 0).all(), "tones never swap order"
    lo = config.STUDIO_CURVE_TOE_L[0]
    assert np.allclose(out[L <= lo], L[L <= lo]), "blacks stay black (dark hair)"
    same, f = face_curve(L, config.STUDIO_FACE_L_TARGET + 5)
    assert f == config.STUDIO_FACE_L_TARGET + 5 and np.array_equal(same, L), "a bright face is never darkened"


# ------------------------------------------------------------ skin smoothing


def test_frequency_smooth_softens_blemishes_keeps_pores_and_spares_the_rest():
    rng = np.random.default_rng(1)
    h = w = 200
    img = np.full((h, w, 3), 0.6, np.float32)
    img += rng.normal(0, 0.01, (h, w, 1)).astype(np.float32)              # pores (fine)
    for y, x in rng.integers(20, 180, (25, 2)):                            # blemishes (mid band)
        cv2.circle(img, (int(x), int(y)), 4, (0.5, 0.5, 0.5), -1)
    skin = np.zeros((h, w), np.float32)
    skin[:, :100] = 1.0
    out = frequency_smooth(img, skin, fw=200.0)
    hp = lambda x: x - cv2.GaussianBlur(x, (0, 0), 1.0)                   # noqa: E731
    mid = lambda x: cv2.GaussianBlur(x, (0, 0), 1.2) - cv2.GaussianBlur(x, (0, 0), 6)  # noqa: E731
    g0, g1 = img[..., 1], out[..., 1]
    assert mid(g1)[:, 10:90].std() < 0.8 * mid(g0)[:, 10:90].std(), "blemishes reduced"
    assert hp(g1)[:, 10:90].std() > 0.6 * hp(g0)[:, 10:90].std(), "pore texture kept: not plastic"
    assert np.array_equal(out[:, 101:], img[:, 101:]), "outside the skin mask untouched"


# ------------------------------------------------------------ mask clean-up


def test_drop_islands_removes_specks_but_keeps_the_person():
    a = np.zeros((300, 300), np.float32)
    cv2.ellipse(a, (150, 180), (90, 120), 0, 0, 360, 1.0, -1)
    a[20:26, 20:26] = 1.0                                                  # a speck of old wall
    a[10:290, 280:290] = 1.0                                               # big, separate: kept
    out, gone = drop_islands(a, fw=100.0)
    assert gone == 36 and out[20:26, 20:26].max() == 0.0
    assert out[180, 150] == 1.0 and out[150, 285] == 1.0


# ------------------------------------------------------------ geometry


def test_cut_out_follows_the_plan_and_continues_the_photo_edge():
    src = np.zeros((100, 80), np.float32)
    src[40:60, 30:50] = 1.0                                                # a square
    src[99, :] = 0.5                                                       # bottom row
    plan = CropPlan(output_id="x", out_size=(140, 240), angle_deg=0.0, center=(40.0, 50.0),
                    box=(10, 20, 80, 140), scale=2.0, top_y=30.0, chin_y=70.0, eye_x=40.0,
                    head_px=40.0, target_pct=40.0, top_source="hair_top", pad={"bottom": 40})
    out = cut_out(src, plan, (140, 240), cv2.INTER_NEAREST)
    m = plan_matrix(plan, (140, 240))
    x, y = m @ np.array([40.0, 50.0, 1.0])                                 # the square's centre
    assert out[int(y), int(x)] == 1.0
    assert out[-1, 70] == 0.5, "below the photo: its last row continues (no hard band)"


def test_studio_checks_keep_only_the_portrait_checks_and_soften_fails():
    def c(id_, level):
        return Check(id_, level, 0, 0, "m")
    kept = studio_checks([c("one_face", "fail"), c("sharpness", "fail"), c("background", "fail"),
                          c("head_size", "fail"), c("exposure", "pass")])
    by = {k.id: k.level for k in kept}
    assert by == {"one_face": "fail", "sharpness": "warn", "exposure": "pass"}


# ------------------------------------------------------------ AI models


@needs_esrgan
def test_esrgan_doubles_odd_sized_images():
    img = np.random.default_rng(0).random((31, 45, 3), dtype=np.float32)
    up = esrgan(img)
    assert up.shape == (62, 90, 3) and up.dtype == np.float32
    assert abs(float(cv2.resize(up, (45, 31), interpolation=cv2.INTER_AREA).mean()) - float(img.mean())) < 0.05


@needs_photo
def test_studio_portrait_end_to_end():
    from engine.image_io import load_image
    from engine.pipeline import analyse, process_document

    an = analyse(load_image(FIXTURE), studio=True)
    res = process_document(an, load_rules()["in-passport"], studio="natural")
    assert res.ok, res.failures
    for r in res.outputs:
        h, w = r.rgb.shape[:2]
        assert w / h == pytest.approx(35 / 45, abs=0.005)
    digital = next(r for r in res.reports if r.kind == "digital")
    assert config.STUDIO_HEAD_PCT[0] - 1 <= digital.measured["head_pct"] <= config.STUDIO_HEAD_PCT_MAX + 1
    assert res.report()["studio"] == "natural" and "timing_ms" not in (res.finish or {})
    out = res.outputs[0].rgb
    corner = out[:20, :20].reshape(-1, 3).mean(axis=0)
    assert 200 < corner.mean() < 255, "a light studio wall, not paper white"
    normal = process_document(analyse(load_image(FIXTURE)), load_rules()["in-passport"])
    assert normal.report()["studio"] is None
