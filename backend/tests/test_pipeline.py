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
import re
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PIL import Image

from engine import config
from engine.crop import MOVE_BACK_MESSAGES, CropFailure, CropPlan, apply_crop, compute_crop
from engine.export import (
    FileSizeError,
    byte_limits,
    encode_jpeg,
    encode_jpeg_to_size,
    render_output,
    render_uncropped,
)
from engine.face import Box, Point
from engine.head import HeadTop
from engine.rules import load_rules
from engine.sheet import make_sheet, photo_size_on_sheet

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
    assert top[0].message == MOVE_BACK_MESSAGES["top"]
    assert "space above your head" in top[0].message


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


# ------------------------------------------------------------ export (synthetic)

def _noise(h=800, w=600, seed=0):
    """Smoothed noise: compresses like a photo (not like pure noise or a flat colour)."""
    rng = np.random.default_rng(seed)
    img = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
    return cv2.GaussianBlur(img, (0, 0), 1.5)


def test_jpeg_search_keeps_highest_quality_under_max():
    img = _noise()
    max_b = 100_000
    data, q = encode_jpeg_to_size(img, None, max_b)
    assert len(data) <= max_b
    assert config.JPEG_QUALITY_MIN <= q < config.JPEG_QUALITY_MAX
    assert len(encode_jpeg(img, q + 1)) > max_b     # one step higher would not fit


def test_jpeg_without_max_uses_top_quality():
    _, q = encode_jpeg_to_size(_noise(200, 150), None, None)
    assert q == config.JPEG_QUALITY_MAX


def test_jpeg_impossible_limits_raise():
    with pytest.raises(FileSizeError) as too_big:
        encode_jpeg_to_size(_noise(), None, 2_000)
    assert too_big.value.too_big
    flat = np.full((100, 100, 3), 128, np.uint8)     # compresses to almost nothing
    with pytest.raises(FileSizeError) as too_small:
        encode_jpeg_to_size(flat, 500_000, None)
    assert not too_small.value.too_big


def test_kb_limits_use_the_stricter_reading():
    out = _output(_doc("in-passport"), "digital")    # 20-100 KB
    assert byte_limits(out) == (20 * 1024, 100 * 1000)


def test_print_output_exact_size_dpi_and_srgb():
    doc = _doc("gb-passport")
    out = _output(doc)                                # 35x45 mm at 600 dpi, jpg + png
    rendered = render_output(_noise(500, 390), out)
    assert rendered.rgb.shape[:2] == (1063, 827)
    assert [f.format for f in rendered.files] == ["jpg", "png"]
    for f in rendered.files:
        img = Image.open(io.BytesIO(f.data))
        assert img.size == (827, 1063)
        assert tuple(round(v) for v in img.info["dpi"]) == (600, 600)
        assert img.info.get("icc_profile")


def test_digital_output_meets_kb_range():
    out = _output(_doc("in-passport"), "digital")     # 630x810, 20-100 KB
    f = render_output(_noise(900, 700), out).files[0]
    lo, hi = byte_limits(out)
    assert lo <= len(f.data) <= hi
    assert Image.open(io.BytesIO(f.data)).size == (630, 810)


def test_uncropped_keeps_whole_photo_and_only_scales_up():
    out = _output(_doc("gb-passport"), "digital")     # min 600 x 750, crop: false
    big = render_uncropped(_noise(1000, 1400), out)
    assert big.rgb.shape[:2] == (1000, 1400)          # big enough: untouched size
    small = render_uncropped(_noise(400, 500), out)
    h, w = small.rgb.shape[:2]
    assert w >= 600 and h >= 750
    assert w / h == pytest.approx(500 / 400, abs=0.01)


# ------------------------------------------------------------ print sheet (synthetic)


@pytest.mark.parametrize("slug, copies", [
    ("gb-passport", 8),       # 35 x 45 mm: 4 x 2
    ("ae-visa", 3),           # 43 x 55 mm: 3 x 1
    ("us-passport", 2),       # 51 x 51 mm: 2 x 1
    ("ca-passport", 2),       # 50 x 70 mm: 2 x 1
])
def test_sheet_layout_and_files(slug, copies):
    doc = _doc(slug)
    out = _output(doc)
    photo = np.full((out.pixel_size()[1], out.pixel_size()[0], 3), (40, 90, 160), np.uint8)
    sheet = make_sheet(photo, out, doc)
    assert sheet.copies == copies
    assert sheet.rgb.shape[:2] == (1200, 1800)
    img = Image.open(io.BytesIO(sheet.jpeg))
    assert img.size == (1800, 1200)
    assert tuple(round(v) for v in img.info["dpi"]) == (300, 300)
    # PDF page = 6 x 4 in = 432 x 288 pt, so it prints at exact size.
    box = re.search(rb"/MediaBox\s*\[\s*([\d.\s]+)\]", sheet.pdf).group(1).split()
    assert [float(v) for v in box] == [0, 0, 432, 288]
    # Photo pixels cover copies * one copy's area (cut marks are outside the photos).
    pw, ph = photo_size_on_sheet(out)
    blue = np.all(np.abs(sheet.rgb.astype(int) - (40, 90, 160)) <= 2, axis=2)
    assert blue.sum() == copies * pw * ph
    grey = np.all(sheet.rgb == config.SHEET_CUT_MARK_RGB, axis=2)
    assert grey.sum() > 0                                # cut marks drawn
    assert sheet.label == f"Photo One · {doc.name} · {out.width_mm:g}x{out.height_mm:g} mm"


# ------------------------------------------------------------ real photo, all documents

needs_photo = pytest.mark.skipif(
    not (FIXTURE.exists() and config.FACE_LANDMARKER_MODEL.exists()
         and config.BG_MODELS[config.BG_MODEL]["file"].exists()),
    reason=(f"Needs {FIXTURE.name} (see fixtures/README.md) and the models: "
            "run `python scripts/download_models.py` from backend/"),
)

SLUGS = sorted(RULES)
# On the fixture (16:9 webcam, head near the top) the Canadian passport does not fit: its
# head is only ~48 % of a 70 mm photo, so it needs much more space above the head than the
# others, and edits are not allowed, so we must not pad. 37 px are missing at the top. The
# correct result is a refusal with the "move back" message, which is what is tested for it.
TOO_TIGHT_ON_FIXTURE = {"ca-passport"}


@pytest.fixture(scope="module")
def fixture_run():
    """Analyse the fixture once (~3 s + model load), then every document (~0.5 s each)."""
    from engine.image_io import load_image
    from engine.pipeline import analyse, process_document

    image = load_image(FIXTURE)
    analysis = analyse(image)
    results = {slug: process_document(analysis, RULES[slug]) for slug in SLUGS}
    return SimpleNamespace(image=image, analysis=analysis, results=results)


def _made(fixture_run, slug):
    """The result for a document that should have been produced."""
    if slug in TOO_TIGHT_ON_FIXTURE:
        pytest.skip(f"{slug} is refused on this fixture (see TOO_TIGHT_ON_FIXTURE)")
    r = fixture_run.results[slug]
    assert not r.failures, [c.to_dict() for c in r.failures]
    return r


@needs_photo
@pytest.mark.parametrize("slug", SLUGS)
def test_every_file_has_exact_pixel_size(fixture_run, slug):
    r = _made(fixture_run, slug)
    doc = RULES[slug]
    assert {f.output_id for f in r.files} == {o.id for o in doc.outputs}
    for out in doc.outputs:
        files = [f for f in r.files if f.output_id == out.id]
        assert sorted(f.format for f in files) == sorted(out.formats)
        for f in files:
            size = Image.open(io.BytesIO(f.data)).size
            if out.crop:
                assert size == out.pixel_size(), f.filename
            else:
                assert size[0] >= out.pixel_size()[0] and size[1] >= out.pixel_size()[1]
            if out.kind == "print":
                img = Image.open(io.BytesIO(f.data))
                assert tuple(round(v) for v in img.info["dpi"]) == (out.dpi, out.dpi)


@needs_photo
@pytest.mark.parametrize("slug", SLUGS)
def test_file_sizes_inside_min_max(fixture_run, slug):
    r = _made(fixture_run, slug)
    for out in RULES[slug].outputs:
        lo, hi = byte_limits(out)
        for f in r.files:
            if f.output_id == out.id and f.format == "jpg":
                assert lo is None or len(f.data) >= lo
                assert hi is None or len(f.data) <= hi


@needs_photo
@pytest.mark.parametrize("slug", SLUGS)
def test_verified_head_size_centring_and_one_face(fixture_run, slug):
    r = _made(fixture_run, slug)
    lo, hi = RULES[slug].head.height_pct
    for rep in r.reports:
        failed = [c.to_dict() for c in rep.checks if not c.passed]
        assert not failed, failed
        ids = {c.id for c in rep.checks}
        assert "one_face" in ids
        if rep.cropped:
            assert {"head_height_pct", "face_centred"} <= ids
            assert lo <= rep.measured["head_pct"] <= hi
    # verified = the files are right. (ok also needs the quality verdict: the fixture's
    # sofa background fails the no-edit documents' background check, see test_checks.py.)
    assert r.verified


@needs_photo
@pytest.mark.parametrize("slug", [s for s in SLUGS if not RULES[s].edits_allowed])
def test_no_edit_documents_keep_the_original_pixels(fixture_run, slug):
    """Background NOT replaced: each cropped output is exactly the untouched photo, cut and
    resized (bit-identical to doing that by hand)."""
    from engine.export import resize_lanczos

    r = _made(fixture_run, slug)
    a = fixture_run.analysis
    for out in RULES[slug].outputs:
        rendered = next(x for x in r.outputs if x.output_id == out.id)
        if not out.crop:
            continue
        plan = compute_crop(a.face, a.head, RULES[slug], out)
        assert plan.angle_deg == 0.0                     # no straightening either
        expected = resize_lanczos(apply_crop(fixture_run.image, plan), out.pixel_size())
        assert np.array_equal(rendered.rgb, expected)


@needs_photo
@pytest.mark.parametrize("slug", [s for s in SLUGS if RULES[s].edits_allowed])
def test_edit_documents_get_the_new_background(fixture_run, slug):
    r = _made(fixture_run, slug)
    target = np.array([int(RULES[slug].background.target[i:i + 2], 16) for i in (1, 3, 5)])
    for rendered in r.outputs:
        # Top corners are background in a head-and-shoulders photo.
        for x in (0, -1):
            assert np.abs(rendered.rgb[0, x].astype(int) - target).max() <= 1


@needs_photo
def test_uk_digital_is_not_cropped(fixture_run):
    r = _made(fixture_run, "gb-passport")
    digital = next(x for x in r.outputs if x.output_id == "digital")
    # The fixture is above the 600 x 750 minimum, so it is the whole photo, pixel for pixel.
    assert np.array_equal(digital.rgb, fixture_run.image)
    rep = next(x for x in r.reports if x.output_id == "digital")
    assert not rep.cropped and any(c.id == "not_cropped" and c.passed for c in rep.checks)


@needs_photo
@pytest.mark.parametrize("slug", SLUGS)
def test_print_sheet(fixture_run, slug):
    r = _made(fixture_run, slug)
    assert r.sheet is not None and r.sheet.copies >= 2
    img = Image.open(io.BytesIO(r.sheet.jpeg))
    assert img.size == (1800, 1200)
    assert tuple(round(v) for v in img.info["dpi"]) == (300, 300)
    assert r.sheet.pdf.startswith(b"%PDF")


@needs_photo
@pytest.mark.parametrize("slug", sorted(TOO_TIGHT_ON_FIXTURE))
def test_tight_photo_is_refused_not_padded(fixture_run, slug):
    r = fixture_run.results[slug]
    assert not RULES[slug].edits_allowed
    assert not r.ok and not r.files and r.sheet is None
    assert [c.id for c in r.failures] == ["crop_space_top"]
    assert r.failures[0].message == MOVE_BACK_MESSAGES["top"]


@needs_photo
def test_refined_face_keeps_count_and_photo_coordinates(fixture_run):
    from engine.face import measure_face

    first = measure_face(fixture_run.image)
    refined = fixture_run.analysis.face
    assert refined.face_count == first.face_count
    assert (refined.image_width, refined.image_height) == (first.image_width, first.image_height)
    # Same face, in photo coordinates: eyes within a few px (only the chin moved noticeably).
    for name in ("left_eye", "right_eye"):
        p, q = getattr(first.face.key_points, name), getattr(refined.face.key_points, name)
        assert abs(p.x - q.x) < 5 and abs(p.y - q.y) < 5


@needs_photo
def test_cli_process(fixture_run, tmp_path, capsys, monkeypatch):
    import json

    from engine import pipeline
    from engine.cli import main

    # The CLI's wiring is what is tested here; reuse the module's analysis instead of running
    # the background model a second time (several seconds).
    monkeypatch.setattr(pipeline, "analyse", lambda image, model=None: fixture_run.analysis)
    assert main(["process", str(FIXTURE), "--doc", "in-passport", "--out-dir", str(tmp_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["document"] == "in-passport"
    for name in ["print.jpg", "print.png", "digital.jpg", "print_debug.png", "digital_debug.png",
                 "sheet.jpg", "sheet.pdf", "report.json"]:
        assert (tmp_path / name).exists(), name
