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
    close_mask,
    drop_unsure_far,
    bg_model_available,
    clean_mask,
    composite,
    estimate_foreground,
    get_bg_session,
    parse_hex,
    refine_edge,
    remove_background,
)
from engine.face import Box, Point
from engine.head import crown_estimate, crown_point, face_axes, hair_top, measure_head_top

FIXTURE = Path(__file__).parent / "fixtures" / "face_front.jpg"


# ------------------------------------------------------------ synthetic


def _fake_face(cx=100.0, eye_y=120.0, chin_y=180.0, face_w=80.0, top=80.0):
    """Just the FaceData fields head.py reads: box, eyes, chin, face edges."""
    kp = SimpleNamespace(
        left_eye=Point(cx + 15, eye_y), right_eye=Point(cx - 15, eye_y), chin=Point(cx, chin_y),
        left_face_edge=Point(cx + face_w / 2, eye_y + 10), right_face_edge=Point(cx - face_w / 2, eye_y + 10),
    )
    return SimpleNamespace(box=Box(cx - face_w / 2, top, face_w, chin_y - top), key_points=kp)


def _rotate_point(p, m):
    """Apply a 2x3 cv2 affine matrix to a Point."""
    x, y = m @ np.array([p.x, p.y, 1.0])
    return Point(float(x), float(y))


def _rotate_fake_face(face, m):
    """The fake face as it would be measured after rotating the photo with matrix m."""
    kp = SimpleNamespace(**{k: _rotate_point(v, m) for k, v in vars(face.key_points).items()})
    pts = np.array([[p.x, p.y] for p in vars(kp).values()])
    (x0, y0), (x1, y1) = pts.min(axis=0), pts.max(axis=0)
    return SimpleNamespace(box=Box(x0, face.box.y, x1 - x0, face.box.height), key_points=kp)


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


def _interior(binary, n):
    """Pixels more than n px inside the outline of `binary`."""
    return cv2.distanceTransform(binary.astype(np.uint8), cv2.DIST_L2, 5) > n


def test_clean_mask_interior_is_fully_opaque():
    alpha = np.zeros((300, 300), np.float32)
    person = _disc(alpha.shape, (150, 150), 120)
    alpha[person] = 1.0
    alpha[_disc(alpha.shape, (150, 200), 30)] = 0.6   # see-through patch above 0.5 ("chest")
    alpha[_disc(alpha.shape, (110, 120), 30)] = 0.3   # faint patch below 0.5, too big for a "hole"
    face = _disc(alpha.shape, (150, 110), 40)
    out, _ = clean_mask(alpha, face)
    assert (out[_interior(person, config.INTERIOR_SOLID_PX)] == 1.0).all()
    assert out[0, 0] == 0.0


def test_clean_mask_keeps_large_empty_gap_after_semi_hole_rule():
    alpha = np.zeros((300, 300), np.float32)
    alpha[_disc(alpha.shape, (150, 150), 120)] = 1.0
    alpha[_disc(alpha.shape, (150, 220), 25)] = 0.02  # arm-to-body gap: real background
    out, _ = clean_mask(alpha, _disc(alpha.shape, (150, 110), 40))
    assert out[220, 150] == 0.0


STRANDS, GAPS = np.arange(42, 70, 4), np.arange(44, 70, 4)


def _hair_scene(seed=0):
    """Dark hair (person, columns < 40) with 1 px strands every 4 px out to column 70, over a
    bright wall. The photo is mixed from the TRUE alpha, as a camera would; the model's alpha
    is that true alpha blurred, so the strands have melted into one soft blob (as in the
    real masks)."""
    rng = np.random.default_rng(seed)
    true = np.zeros((60, 120), np.float32)
    true[:, :40] = 1.0
    true[:, STRANDS] = 1.0
    hair, wall = np.array([45, 35, 30], np.float32), np.array([235, 235, 230], np.float32)
    photo = true[..., None] * hair + (1 - true[..., None]) * wall
    guide = np.clip(photo + rng.normal(0, 3, photo.shape), 0, 255).astype(np.uint8)
    alpha = cv2.GaussianBlur(true, (0, 0), 2.0)
    band = (alpha > 0.01) & (alpha < 0.99)
    return guide, alpha, band


def test_refine_edge_keeps_alpha_in_range_and_outside_band_unchanged():
    rng = np.random.default_rng(1)
    guide = rng.integers(0, 256, (80, 120, 3), dtype=np.uint8)   # worst case: pure noise
    alpha = rng.random((80, 120)).astype(np.float32)
    band = np.zeros(alpha.shape, bool)
    band[20:60, 30:90] = True
    out = refine_edge(alpha, guide, band)
    assert out.dtype == np.float32 and out.shape == alpha.shape
    assert out.min() >= 0.0 and out.max() <= 1.0
    assert np.array_equal(out[~band], alpha[~band])


def test_refine_edge_brings_strands_back():
    guide, alpha, band = _hair_scene()
    out = refine_edge(alpha, guide, band)
    model_contrast = alpha[:, STRANDS].mean() - alpha[:, GAPS].mean()
    out_contrast = out[:, STRANDS].mean() - out[:, GAPS].mean()
    assert model_contrast < 0.05                   # the model's blob: strands invisible
    assert out_contrast > 0.2                      # after: strands stand out from the gaps
    assert out[:, GAPS].mean() < 0.05              # the wall between strands is background again
    assert out[:, STRANDS].mean() >= alpha[:, STRANDS].mean()  # strands are not thinned


def test_refine_edge_removes_bright_halo():
    guide, alpha, band = _hair_scene()
    # A bright light seen between the strands that the model marked as more than half person.
    leak = np.zeros(alpha.shape, bool)
    leak[20:30, GAPS] = True
    alpha[leak] = 0.6
    out = refine_edge(alpha, guide, band)
    assert out[leak].max() < 0.05


def test_refine_edge_never_lowers_alpha_inside_protected_face(monkeypatch):
    guide, alpha, band = _hair_scene()
    leak = np.zeros(alpha.shape, bool)
    leak[20:30, GAPS] = True
    alpha[leak] = 0.6
    out = refine_edge(alpha, guide, band, protect=leak)  # pretend the leak is face skin
    # Inside `protect` the result must equal guided-filter-only (halo rule switched off).
    monkeypatch.setattr(config, "HALO_MIN_LUMA", 2.0)
    monkeypatch.setattr(config, "HALO_FULL_LUMA", 2.0)
    monkeypatch.setattr(config, "HALO_MIN_CONTRAST", 5.0)   # contrast gate off too
    monkeypatch.setattr(config, "HALO_FULL_CONTRAST", 6.0)
    guided_only = refine_edge(alpha, guide, band)
    assert np.allclose(out[leak], guided_only[leak])
    assert out[leak].min() > 0.1                         # i.e. not removed as a halo


def test_refine_edge_does_not_touch_dark_pixels_beyond_guided_filter():
    guide, alpha, band = _hair_scene()
    # A dark background (all pixels below HALO_MIN_LUMA): only the guided filter may act,
    # so the halo rule cannot thin dark hair.
    dark = (guide // 4).astype(np.uint8)
    out = refine_edge(alpha, dark, band)
    assert out[:, STRANDS].mean() > 0.2


def test_close_mask_does_not_fill_wall_strip_at_image_border():
    """A narrow wall strip between the person and the photo's side must stay wall (OpenCV's
    default border made the closing fill it: a blocky wall notch beside the shoulder)."""
    m = np.zeros((80, 100), np.uint8)
    m[:, :94] = 1                              # person up to 6 px from the right border
    plain = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13)))
    assert plain[:, 94:].all(), "the old behaviour this guards against"
    assert not close_mask(m, 6)[:, 94:].any()


def test_close_mask_still_closes_notches_and_keeps_border_rows():
    m = np.zeros((80, 100), np.uint8)
    m[30:, 20:80] = 1                          # body running off the bottom edge
    m[30:40, 48:52] = 0                        # a 4 px notch from the top of the body
    out = close_mask(m, 4)
    assert out[31:40, 48:52].all(), "notch narrower than the disk is closed (all but its mouth row)"
    assert out[-1, 20:80].all(), "the bottom rows at the image border are kept"
    assert not out[:, :18].any() and not out[:, 82:].any()


def _flap_mask(raw_peak):
    """Head (disc, model sure) + a flap 30 px to its left joined at the bottom, as (alpha, raw)."""
    a = np.zeros((160, 160), np.float32)
    a[_disc(a.shape, (100, 80), 45)] = 1.0
    a[30:130, 20:34] = 1.0                     # 14 px wide flap, left of the head
    a[120:140, 20:80] = 1.0                    # joined to the body at its bottom
    raw = a.copy()
    raw[30:120, 20:34] = raw_peak              # what the model thought of the flap
    return a, raw


def test_drop_unsure_far_removes_what_the_model_doubted_far_from_the_head():
    a, raw = _flap_mask(0.7)
    out = drop_unsure_far(a, raw, np.ones_like(a, bool), max_dist=10)
    assert out[30:105, 20:34].max() == 0.0, "the flap is gone (except within 10 px of sure pixels)"
    assert (out[_disc(a.shape, (100, 80), 45)] == 1.0).all(), "the head is untouched"


def test_drop_unsure_far_keeps_what_the_model_was_sure_of():
    a, raw = _flap_mask(0.95)
    assert np.array_equal(drop_unsure_far(a, raw, np.ones_like(a, bool), max_dist=10), a)


def test_drop_unsure_far_keeps_the_soft_edge_next_to_the_hair():
    a = np.zeros((100, 100), np.float32)
    a[_disc(a.shape, (50, 50), 30)] = 1.0
    raw = cv2.GaussianBlur(a, (0, 0), 3)       # soft, unsure edge 2-8 px wide
    a = raw.copy()
    out = drop_unsure_far(a, raw, np.ones_like(a, bool), max_dist=10)
    # Only the blur's faint far tail may go (invisible); the edge itself stays.
    assert np.array_equal(out[a >= 0.05], a[a >= 0.05])


def test_drop_unsure_far_only_in_its_zone():
    a, raw = _flap_mask(0.7)
    assert np.array_equal(drop_unsure_far(a, raw, np.zeros_like(a, bool), max_dist=10), a)


def test_refine_edge_hair_colour_decides_dark_hair_on_dark_wall():
    """Black hair on a navy wall of the same brightness: brightness cannot tell them apart,
    the hue can. In the hair zone an unsure strip of hair-coloured pixels goes UP and an unsure
    strip of wall-coloured pixels goes DOWN."""
    hair, wall = np.array([36, 33, 28], np.uint8), np.array([32, 43, 65], np.uint8)
    img = np.empty((120, 120, 3), np.uint8)
    img[:] = wall
    img[60:] = hair                            # hair below row 60
    alpha = np.zeros((120, 120), np.float32)
    alpha[60:] = 1.0
    alpha[56:60] = 0.5                         # unsure, wall-coloured (above the hair)
    alpha[60:64] = 0.5                         # unsure, hair-coloured (top rows of the hair)
    band = np.zeros_like(alpha, bool)
    band[50:72] = True
    out = refine_edge(alpha, img, band, fill_zone=np.ones_like(alpha, bool))
    assert out[60:64, 20:100].mean() > 0.9
    assert out[56:60, 20:100].mean() < 0.15
    no_fill = refine_edge(alpha, img, band)
    assert no_fill[60:64, 20:100].mean() < 0.9, "without the colour step the strip stays unsure"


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


@pytest.mark.parametrize("angle", [15, -15])
def test_crown_point_follows_tilted_head(angle):
    face = _fake_face(eye_y=120, chin_y=180)
    m = cv2.getRotationMatrix2D((100, 150), angle, 1.0)   # rotate the "photo" about the head
    tilted = _rotate_fake_face(face, m)
    expected = _rotate_point(Point(*crown_point(face)), m)
    got = crown_point(tilted)
    assert got == pytest.approx((expected.x, expected.y), abs=0.01)


@pytest.mark.parametrize("angle", [15, -15])
def test_head_confidence_does_not_drop_with_tilt(angle):
    # Head = an upright ellipse (taller than wide, like a real head) whose top is exactly
    # where the crown estimate puts it; then the photo is rotated.
    face = _fake_face(cx=150, eye_y=160, chin_y=220, face_w=90)     # crown at y = 100
    upright = np.zeros((360, 300), np.float32)
    cv2.ellipse(upright, (150, 175), (55, 75), 0, 0, 360, 1.0, -1)  # top at y = 100
    m = cv2.getRotationMatrix2D((150, 175), angle, 1.0)
    tilted = cv2.warpAffine(upright, m, (300, 360))
    straight = measure_head_top(upright, face)
    leaning = measure_head_top(tilted, _rotate_fake_face(face, m))
    assert straight.confidence > 0.95
    assert leaning.confidence == pytest.approx(straight.confidence, abs=0.03)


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
def test_real_mask_interior_is_fully_opaque(photo):
    a = photo.bg.alpha
    inside = _interior(a > config.MASK_THRESHOLD, config.INTERIOR_SOLID_PX)
    assert inside.any() and (a[inside] == 1.0).all()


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
def test_crown_estimate_on_rotated_photo_matches_upright(photo):
    """Same face rotated 15 degrees: same head height, and the crown lands where the upright
    crown lands after the same rotation. Landmarks only (no background model): fast."""
    from engine.face import measure_face

    img = photo.image
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), 15, 1.0)
    # Enlarge the canvas so no corner (and none of the head) is cut off by the rotation.
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    rotated = cv2.warpAffine(img, m, (nw, nh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    rot_face = measure_face(rotated).face
    assert rot_face is not None

    _, _, d_up = face_axes(photo.face.face)
    _, _, d_rot = face_axes(rot_face)
    assert d_rot == pytest.approx(d_up, rel=0.05)               # same head height
    expected = _rotate_point(Point(*crown_point(photo.face.face)), m)
    got = crown_point(rot_face)
    assert np.hypot(got[0] - expected.x, got[1] - expected.y) < 0.05 * 2 * d_up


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
