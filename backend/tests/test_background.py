"""Tests for engine/background.py and engine/head.py.

Two groups:
- Synthetic tests (always run): small drawn masks test clean-up, hair top and
  compositing without any model.
- Real-photo tests: need tests/fixtures/face_front.jpg, the MediaPipe model and the
  background model config.BG_MODEL (python scripts/download_models.py). Skipped otherwise.
"""
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from engine import config
from engine.background import (
    bg_model_available,
    clean_mask,
    composite,
    estimate_foreground,
    get_bg_session,
    parse_hex,
    remove_background,
)
from engine.face import Box, Point
from engine.head import crown_estimate, hair_top, measure_head_top

FIXTURE = Path(__file__).parent / "fixtures" / "face_front.jpg"


# ------------------------------------------------------------ synthetic


def _fake_face(cx=100.0, eye_y=120.0, chin_y=180.0, face_w=80.0, top=80.0):
    """Just the FaceData fields head.py reads: box, eyes, chin."""
    kp = SimpleNamespace(left_eye=Point(cx + 15, eye_y), right_eye=Point(cx - 15, eye_y), chin=Point(cx, chin_y))
    return SimpleNamespace(box=Box(cx - face_w / 2, top, face_w, chin_y - top), key_points=kp)


def _disc(shape, centre, radius):
    m = np.zeros(shape, np.uint8)
    cv2.circle(m, centre, radius, 1, -1)
    return m.astype(bool)


def test_clean_mask_keeps_face_region_and_drops_others():
    alpha = np.zeros((200, 300), np.float32)
    person = _disc(alpha.shape, (80, 100), 50)
    other = _disc(alpha.shape, (240, 100), 40)      # a second person / object
    alpha[person | other] = 1.0
    face = _disc(alpha.shape, (80, 100), 20)
    out, stats = clean_mask(alpha, face)
    assert out[100, 80] > 0.99
    assert out[100, 240] == 0.0
    assert stats.removed_blob_frac == pytest.approx(other.sum() / (person | other).sum(), abs=0.01)


def test_clean_mask_fills_small_holes_but_not_big_gaps():
    alpha = np.zeros((300, 300), np.float32)
    alpha[_disc(alpha.shape, (150, 150), 120)] = 1.0
    face = _disc(alpha.shape, (150, 150), 60)        # face area ~ 11300 px
    small_hole = _disc(alpha.shape, (150, 110), 5)   # ~80 px  < 2% of face  -> filled
    big_gap = _disc(alpha.shape, (150, 220), 25)     # ~1960 px > 2% of face -> kept
    alpha[small_hole | big_gap] = 0.0
    out, stats = clean_mask(alpha, face)
    assert out[110, 150] > 0.99
    assert out[220, 150] == 0.0
    assert stats.holes_filled_px == small_hole.sum()


def test_clean_mask_background_stays_exactly_zero():
    alpha = np.zeros((100, 100), np.float32)
    alpha[30:70, 30:70] = 1.0
    out, _ = clean_mask(alpha, _disc(alpha.shape, (50, 50), 10))
    assert out[0, 0] == 0.0 and out[50, 5] == 0.0
    assert 0.0 < out[50, 30] < 1.0                   # the edge is softened


def test_hair_top_finds_first_full_enough_row():
    alpha = np.zeros((300, 200), np.float32)
    alpha[_disc(alpha.shape, (100, 150), 90)] = 1.0  # head from row 60 down
    alpha[20:25, 99:101] = 1.0                       # two stray hairs: too thin to count
    face = _fake_face(cx=100, eye_y=150, chin_y=220, face_w=120, top=100)
    top = hair_top(alpha, face)
    assert 60 <= top <= 66


def test_hair_top_none_when_nothing_above_eyes():
    alpha = np.zeros((300, 200), np.float32)
    assert hair_top(alpha, _fake_face()) is None
    head = measure_head_top(alpha, _fake_face())
    assert head.source == "crown_estimate" and head.confidence == 0.0


def test_crown_estimate_arithmetic():
    face = _fake_face(eye_y=120, chin_y=180)
    assert crown_estimate(face) == pytest.approx(120 - config.CROWN_K * 60)


def test_head_confidence_drops_when_estimates_disagree():
    face = _fake_face(eye_y=120, chin_y=180)        # crown estimate = 60 with K=1
    agree = np.zeros((300, 200), np.float32)
    agree[60:, 50:150] = 1.0
    far = np.zeros((300, 200), np.float32)
    far[5:, 50:150] = 1.0                            # 55 px above: almost one eye-chin distance
    assert measure_head_top(agree, face).confidence > 0.9
    assert measure_head_top(far, face).confidence < 0.1


def test_composite_is_exact_where_alpha_is_zero_or_one():
    img = np.full((10, 10, 3), 77, np.uint8)
    alpha = np.zeros((10, 10), np.float32)
    alpha[4:6, 4:6] = 1.0
    out = composite(img, alpha, None, "#3366CC")
    assert tuple(out[0, 0]) == (0x33, 0x66, 0xCC)
    assert tuple(out[5, 5]) == (77, 77, 77)


@pytest.mark.parametrize("bad", ["white", "#FFF", "#GGGGGG", "", "#1234567"])
def test_bad_hex_rejected(bad):
    with pytest.raises(ValueError, match="#RRGGBB"):
        parse_hex(bad)


# ------------------------------------------------------------ real photo

def _needs(model: str):
    """Skip if the photo or a needed model file is missing."""
    return pytest.mark.skipif(
        not (FIXTURE.exists() and config.FACE_LANDMARKER_MODEL.exists() and bg_model_available(model)),
        reason=(
            f"Needs {FIXTURE.name} (see fixtures/README.md) and the models "
            f"face_landmarker.task + {model}.onnx: run `python scripts/download_models.py` from backend/"
        ),
    )


# Real-photo tests with the default model (config.BG_MODEL = isnet-general-use, ~2 s/photo).
real = _needs(config.BG_MODEL)
# The same checks with birefnet-portrait (~2.5 min/photo): only with `pytest -m slow`.
BIREFNET = "birefnet-portrait"
slow_birefnet = [pytest.mark.slow, _needs(BIREFNET)]


@pytest.fixture(scope="module")
def photo():
    from engine.face import measure_face
    from engine.image_io import load_image

    image = load_image(FIXTURE)
    face = measure_face(image)
    result = remove_background(image, face)   # the slow part: run once for the module
    return SimpleNamespace(image=image, face=face, bg=result)


@real
def test_mask_covers_face_centre_not_corners(photo):
    a = photo.bg.alpha
    assert a.shape == photo.image.shape[:2]
    b = photo.face.face.box
    assert a[int(b.y + b.height / 2), int(b.x + b.width / 2)] > 0.9
    for y, x in [(0, 0), (0, -1), (-1, 0), (-1, -1)]:
        assert a[y, x] < 0.1
    assert photo.bg.flags.face_fully_foreground


@real
@pytest.mark.parametrize("colour", ["#FFFFFF", "#3366CC"])
def test_composite_corners_are_exact_background(photo, colour):
    fg = estimate_foreground(photo.image, photo.bg.alpha, photo.bg.crop_box)
    out = composite(photo.image, photo.bg.alpha, fg, colour)
    expected = parse_hex(colour)
    for y, x in [(0, 0), (0, -1), (-1, 0), (-1, -1)]:
        assert tuple(out[y, x]) == expected


@real
def test_hair_top_above_forehead_below_image_top(photo):
    head = measure_head_top(photo.bg.alpha, photo.face.face)
    assert head.hair_top_y is not None
    assert 0 < head.hair_top_y < photo.face.face.key_points.forehead_top.y


@real
def test_crown_between_hair_top_and_eyes(photo):
    face = photo.face.face
    head = measure_head_top(photo.bg.alpha, face)
    eye_y = (face.key_points.left_eye.y + face.key_points.right_eye.y) / 2
    slack = 0.25 * (face.key_points.chin.y - eye_y)   # "roughly": hair adds some height
    assert head.hair_top_y - slack <= head.crown_y <= eye_y


@real
def test_model_session_is_reused(photo):
    first = get_bg_session()
    remove_background(photo.image, photo.face)
    assert get_bg_session() is first


@real
def test_cli_bg(tmp_path, capsys):
    import json

    from engine.cli import main

    out = tmp_path / "result.png"
    assert main(["bg", str(FIXTURE), "--color", "#FFFFFF", "--out", str(out)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert {"flags", "head", "timing_ms"} <= set(printed)
    for name in ["result.png", "result_mask.png", "result_debug.png"]:
        assert (tmp_path / name).exists(), name


# ------------------------------------------- birefnet-portrait (pytest -m slow)


@pytest.fixture(scope="module")
def birefnet_bg():
    from engine.background import release_bg_session
    from engine.face import measure_face
    from engine.image_io import load_image

    image = load_image(FIXTURE)
    face = measure_face(image)
    result = remove_background(image, face, BIREFNET)  # ~2.5 min on a laptop CPU: run once
    release_bg_session(BIREFNET)                       # free its several GB of memory
    return SimpleNamespace(image=image, face=face, bg=result)


@slow_birefnet[0]
@slow_birefnet[1]
def test_birefnet_mask_and_head_top(birefnet_bg):
    r = birefnet_bg
    assert r.bg.model == BIREFNET
    b = r.face.face.box
    assert r.bg.alpha[int(b.y + b.height / 2), int(b.x + b.width / 2)] > 0.9
    for y, x in [(0, 0), (0, -1), (-1, 0), (-1, -1)]:
        assert r.bg.alpha[y, x] < 0.1
    assert r.bg.flags.face_fully_foreground
    head = measure_head_top(r.bg.alpha, r.face.face)
    assert 0 < head.hair_top_y < r.face.face.key_points.forehead_top.y


@slow_birefnet[0]
@slow_birefnet[1]
def test_birefnet_composite_corners_exact(birefnet_bg):
    r = birefnet_bg
    out = composite(r.image, r.bg.alpha, estimate_foreground(r.image, r.bg.alpha, r.bg.crop_box), "#FFFFFF")
    for y, x in [(0, 0), (0, -1), (-1, 0), (-1, -1)]:
        assert tuple(out[y, x]) == (255, 255, 255)
