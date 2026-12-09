"""Tests for part 5: engine/checks.py quality checks, the pipeline verdict/status, the CLI
`check` command and scripts/check_all.py.

Two groups:
- Synthetic (always run): the Check type, thresholds/overrides, child relaxations, and the
  checks that need no face model (background, resolution, mask quality, pose numbers).
- Fixture photo (needs tests/fixtures/face_front.jpg + the models): the photo is analysed
  ONCE (~3 s). Pixel-only changes (darken, blur, shadow, white top) reuse its landmarks,
  since they do not move the face; geometric changes (rotate, crop, two faces) are
  re-measured with measure_face only (~0.1 s each, no background model).
"""
import dataclasses
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from pydantic import ValidationError

from engine import checks, config
from engine.checks import Check, relaxations, verdict
from engine.rules import Document, load_rules

FIXTURE = Path(__file__).parent / "fixtures" / "face_front.jpg"
RULES = load_rules()
T = config.quality_for()          # default thresholds


# ------------------------------------------------------------ Check type


def test_check_levels_and_dict():
    c = Check("x", "warn", 1.5, 2, "do this")
    assert c.passed                                   # a warning is not a failure
    assert c.to_dict() == {"id": "x", "level": "warn", "passed": True, "value": 1.5,
                           "threshold": 2, "message": "do this"}
    assert not Check.from_bool("y", False, 0, 1, "m").passed
    assert Check.from_bool("y", True, 0, 1, "m").level == "pass"
    with pytest.raises(ValueError):
        Check("z", "maybe", 0, 0, "")


def test_verdict_is_the_worst_level():
    mk = lambda lv: Check("a", lv, 0, 0, "")  # noqa: E731
    assert verdict([]) == "pass"
    assert verdict([mk("pass"), mk("warn")]) == "warn"
    assert verdict([mk("warn"), mk("fail"), mk("pass")]) == "fail"


# ------------------------------------------------------------ thresholds and overrides


def test_overrides_replace_only_their_keys():
    t = config.quality_for({"yaw_max_deg": 3.0})
    assert t["yaw_max_deg"] == 3.0 and t["pitch_max_deg"] == config.QUALITY["pitch_max_deg"]
    assert config.QUALITY["yaw_max_deg"] != 3.0       # defaults untouched


def test_rules_reject_an_unknown_override_key():
    data = RULES["in-passport"].model_dump(mode="json")
    data["quality_overrides"] = {"yaw_max_deg": 5}
    assert Document.model_validate(data).quality_overrides == {"yaw_max_deg": 5}
    data["quality_overrides"] = {"yaw_maximum": 5}    # typo
    with pytest.raises(ValidationError, match="unknown quality_overrides"):
        Document.model_validate(data)


def test_rules_eye_line_pct_must_be_a_range():
    data = RULES["in-passport"].model_dump(mode="json")
    data["head"]["eye_line_pct"] = [70, 50]
    with pytest.raises(ValidationError, match="eye_line_pct"):
        Document.model_validate(data)


def test_child_relaxations_include_older_groups():
    doc = RULES["in-passport"]                        # under_10 + under_1 relaxations
    assert relaxations(doc, None) == set()
    baby = relaxations(doc, "under_1")
    assert {"eyes_open_relaxed", "pose_relaxed", "expression_relaxed", "head_size_relaxed"} <= baby
    assert "eyes_open_relaxed" not in relaxations(doc, "under_10")
    with pytest.raises(ValueError):
        relaxations(doc, "teen")


# ------------------------------------------------------------ number-only checks


def _pose(yaw=0.0, pitch=0.0, roll=0.0):
    return SimpleNamespace(yaw=yaw, pitch=pitch, roll=roll)


def test_pose_roll_fails_only_without_edits():
    assert checks.check_pose(_pose(roll=10), edits_allowed=False, t=T).level == "fail"
    assert checks.check_pose(_pose(roll=10), edits_allowed=True, t=T).level == "pass"   # we straighten
    big = checks.check_pose(_pose(roll=20), edits_allowed=True, t=T)
    assert big.level == "warn" and "tilted" in big.message                              # too big to fix safely
    assert checks.check_pose(_pose(yaw=15), edits_allowed=True, t=T).level == "fail"
    assert checks.check_pose(_pose(pitch=-15), edits_allowed=True, t=T).level == "fail"
    assert checks.check_pose(_pose(yaw=15), True, T, relaxed=True).level == "warn"


def test_pose_names_every_problem():
    c = checks.check_pose(_pose(yaw=15, roll=10), edits_allowed=False, t=T)
    assert "Turn to face" in c.message and "tilted" in c.message


@pytest.mark.parametrize("upscale, level", [(1.2, "pass"), (2.5, "warn"), (3.5, "fail")])
def test_resolution(upscale, level):
    assert checks.check_resolution(upscale, T).level == level


def test_mask_quality():
    assert checks.check_mask_quality(0.3, T).level == "pass"
    assert checks.check_mask_quality(0.9, T).level == "warn"


def test_framing_head_size_and_eye_line_from_verify_numbers():
    m = {"head_pct": 60.0, "eye_y": 400.0, "height": 1000}
    small = checks.check_framing_head_size(m, (70, 80))
    assert small.level == "fail" and "closer" in small.message
    assert checks.check_framing_head_size(m, (70, 80), relaxed=True).level == "warn"
    assert checks.check_framing_head_size({**m, "head_pct": 75}, (70, 80)).level == "pass"
    # eye line 60 % above the bottom edge
    assert checks.check_framing_eye_line(m, (56, 69)).level == "pass"
    assert checks.check_framing_eye_line(m, (65, 70)).level == "fail"


# ------------------------------------------------------------ background (synthetic)


def _wall(rgb, w=400, h=300):
    """A wall of one colour with a dark 'person' ellipse in the middle; alpha = the ellipse."""
    img = np.empty((h, w, 3), np.uint8)
    img[:] = rgb
    alpha = np.zeros((h, w), np.float32)
    cv2.ellipse(alpha, (w // 2, h), (w // 5, h // 2), 0, 0, 360, 1.0, -1)
    img[alpha > 0.5] = (60, 40, 30)
    return img, alpha


BOX = (0, 0, 400, 300)


def test_background_plain_white_passes():
    img, alpha = _wall((245, 245, 245))
    c = checks.check_background(img, alpha, BOX, ["white", "off_white"], T)
    assert c.level == "pass", c.value


def test_background_gradient_fails():
    img, alpha = _wall((245, 245, 245))
    ramp = np.linspace(1.0, 0.55, img.shape[1])[None, :, None]  # light falling off to the right
    bg = alpha < 0.5
    img[bg] = (img * ramp).astype(np.uint8)[bg]
    c = checks.check_background(img, alpha, BOX, ["white", "off_white"], T)
    assert c.level == "fail" and c.value["range"] > T["bg_range_max"]
    # Says the background cannot be fixed for this document, what is wrong, and what to do.
    assert c.message.startswith("For this document we can't change or remove the background")
    assert "shadow or uneven light" in c.message and "plain white wall" in c.message
    assert "objects" not in c.message


def test_background_pattern_fails():
    img, alpha = _wall((245, 245, 245))
    bg = alpha < 0.5
    stripes = img.copy()
    stripes[:, (np.arange(img.shape[1]) // 6) % 2 == 1] = (170, 170, 170)
    img[bg] = stripes[bg]
    c = checks.check_background(img, alpha, BOX, ["white", "off_white"], T)
    assert c.level == "fail" and c.value["texture"] > T["bg_texture_max"]


def test_background_colour_must_be_accepted():
    blue, alpha = _wall((90, 140, 220))
    assert checks.check_background(blue, alpha, BOX, ["white"], T).level == "fail"
    cream, alpha = _wall((250, 238, 205))
    assert checks.check_background(cream, alpha, BOX, ["white"], T).level == "fail"
    gb = checks.check_background(cream, alpha, BOX, ["cream", "light_grey", "white"], T)
    assert gb.level == "pass" and "cream" in gb.value["families"]


def test_background_pure_white_passes_and_navy_fails():
    white, alpha = _wall((255, 255, 255))
    assert checks.check_background(white, alpha, BOX, ["white", "off_white"], T).level == "pass"
    navy, alpha = _wall((20, 30, 70))
    c = checks.check_background(navy, alpha, BOX, ["white", "off_white"], T)
    assert c.level == "fail" and c.value["families"] == []


def test_background_ignores_rows_below_the_chin():
    """A shoulder the mask missed (eval perfect.jpg) sits below the chin: it must not count
    as background."""
    img, alpha = _wall((255, 255, 255))
    img[220:, 300:] = (120, 190, 210)                # light-blue shirt, alpha 0 (mask missed it)
    assert checks.check_background(img, alpha, BOX, ["white"], T).level == "fail"
    c = checks.check_background(img, alpha, BOX, ["white"], T, bottom_y=200)
    assert c.level == "pass" and c.value["region"] == [0, 0, 400, 200]


def test_background_hidden_by_the_person_fails():
    img = np.full((300, 400, 3), 245, np.uint8)
    alpha = np.ones((300, 400), np.float32)          # person fills the frame
    assert checks.check_background(img, alpha, BOX, ["white"], T).level == "fail"


# ------------------------------------------------------------ fixture photo

needs_photo = pytest.mark.skipif(
    not (FIXTURE.exists() and config.FACE_LANDMARKER_MODEL.exists()
         and config.BG_MODELS[config.BG_MODEL]["file"].exists()),
    reason=f"Needs {FIXTURE.name} (see fixtures/README.md) and the models (scripts/download_models.py)",
)

FACE_CHECKS = {"one_face", "pose", "eyes_open", "gaze", "expression", "sharpness", "exposure", "lighting"}


@pytest.fixture(scope="module")
def fx():
    from engine.image_io import load_image
    from engine.pipeline import analyse

    image = load_image(FIXTURE)
    a = analyse(image)
    return SimpleNamespace(image=image, analysis=a, face=a.face.face)


def _levels(cs):
    return {c.id: c.level for c in cs}


def _measure(image):
    from engine.face import measure_face

    return measure_face(np.ascontiguousarray(image))


def _with(face, landmarks=None, **blend):
    """The fixture face with some landmarks / blendshape scores changed."""
    return dataclasses.replace(face, landmarks=landmarks or face.landmarks,
                               blendshapes={**face.blendshapes, **blend})


def _eye_width(face):
    a, b = checks._pts(face, checks.EYE_LEFT["corners"])
    return float(np.linalg.norm(b - a))


@needs_photo
def test_fixture_passes_the_face_checks_for_an_edit_document(fx):
    doc = RULES["in-passport"]
    got = _levels(checks.run_checks(fx.analysis, doc))
    assert FACE_CHECKS <= set(got)
    assert not [k for k in FACE_CHECKS if got[k] == "fail"], got


@needs_photo
def test_fixture_is_final_for_in_passport(fx):
    from engine.pipeline import process_document

    r = process_document(fx.analysis, RULES["in-passport"])
    assert r.verdict in ("pass", "warn") and r.status == "final" and r.ok
    rep = r.report()
    assert rep["status"] == "final" and {c["id"] for c in rep["checks"]} >= FACE_CHECKS


@needs_photo
def test_failed_photo_still_makes_files_marked_preview(fx):
    """us-passport: no edits, and the fixture's sofa + cream wall is not a plain white
    background, so the verdict is fail, but the files exist as a preview."""
    from engine.pipeline import process_document

    r = process_document(fx.analysis, RULES["us-passport"], debug=True)
    bg = next(c for c in r.quality if c.id == "background")
    assert bg.level == "fail" and "can't change or remove the background" in bg.message
    assert "plain white wall" in bg.message
    assert r.verdict == "fail" and r.status == "preview" and not r.ok
    assert r.files and r.verified                     # the files themselves are correct
    assert r.report()["status"] == "preview"
    assert r.debug["checks"].shape[0] == 1000         # checks debug image made


@needs_photo
def test_no_face_gives_one_face_fail_and_no_files(fx):
    from engine.pipeline import Analysis, process_document

    blank = np.full((480, 640, 3), 200, np.uint8)
    fm = _measure(blank)
    assert fm.face_count == 0
    r = process_document(Analysis(blank, fm), RULES["in-passport"])
    assert _levels(r.quality) == {"one_face": "fail"}
    assert r.status == "none" and r.verdict == "fail" and not r.files


@needs_photo
def test_two_faces_fail(fx):
    two = np.hstack([fx.image, fx.image])
    c = checks.check_one_face(_measure(two).face_count)
    assert c.level == "fail" and "Only you" in c.message


@needs_photo
def test_darkened_photo_fails_exposure(fx):
    dark = (fx.image * 0.25).astype(np.uint8)
    c = checks.check_exposure(dark, fx.face, T)
    assert c.level == "fail" and "too dark" in c.message
    assert checks.check_exposure(fx.image, fx.face, T).level == "pass"


@needs_photo
def test_overexposed_photo_fails_exposure(fx):
    bright = np.clip(fx.image.astype(np.float32) * 2.6, 0, 255).astype(np.uint8)
    assert checks.check_exposure(bright, fx.face, T).level == "fail"


@needs_photo
def test_blurred_photo_fails_sharpness(fx):
    blurred = cv2.GaussianBlur(fx.image, (0, 0), 8)
    assert checks.check_sharpness(blurred, fx.face, T).level == "fail"
    assert checks.check_sharpness(fx.image, fx.face, T).level != "fail"


def test_sharpness_ignores_brightness_and_contrast():
    """The same detail, darker and flatter, must score (almost) the same: the crop is
    contrast-normalised before the Laplacian (part 6b)."""
    from types import SimpleNamespace

    rng = np.random.default_rng(0)
    detail = cv2.GaussianBlur(rng.integers(0, 256, (300, 300)).astype(np.float32), (0, 0), 1.5)
    detail = cv2.normalize(detail, None, 40, 220, cv2.NORM_MINMAX)
    rgb = np.repeat(detail[..., None], 3, axis=2).astype(np.uint8)
    face = SimpleNamespace(box=SimpleNamespace(x=0, y=0, width=300, height=300))
    base = checks.sharpness_value(rgb, face)
    dark = checks.sharpness_value((rgb * 0.4).astype(np.uint8), face)            # darker
    flat = checks.sharpness_value((rgb * 0.3 + 120).astype(np.uint8), face)      # less contrast
    assert dark == pytest.approx(base, rel=0.1) and flat == pytest.approx(base, rel=0.1)
    # A uniform crop has no detail: the std floor stops noise being blown up.
    assert checks.sharpness_value(np.full((300, 300, 3), 128, np.uint8), face) == 0.0


@needs_photo
def test_dark_photo_does_not_fail_sharpness(fx):
    dark = (fx.image.astype(np.float32) * 0.55).astype(np.uint8)
    assert checks.check_sharpness(dark, fx.face, T).level == "pass"


@needs_photo
def test_side_shadow_fails_lighting(fx):
    shadowed = fx.image.copy()
    nose_x = int(fx.face.key_points.nose_tip.x)
    shadowed[:, :nose_x] = (shadowed[:, :nose_x] * 0.35).astype(np.uint8)
    c = checks.check_lighting(shadowed, fx.face, T)
    assert c.level == "fail" and "shadow" in c.message


@needs_photo
def test_rotated_photo_pose_depends_on_edits(fx):
    h, w = fx.image.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), 12, 1.0)
    rotated = cv2.warpAffine(fx.image, m, (w, h), borderMode=cv2.BORDER_REPLICATE)
    face = _measure(rotated).face
    assert abs(face.pose.roll) > 8
    assert checks.check_pose(face.pose, RULES["us-passport"].edits_allowed, T).level == "fail"
    assert checks.check_pose(face.pose, RULES["in-passport"].edits_allowed, T).level != "fail"


@needs_photo
def test_face_touching_the_side_fails_framing(fx):
    b = fx.face.box
    x0 = int(b.x + 0.03 * b.width)                    # cut a sliver off the image-left cheek
    cropped = fx.image[:, x0:]
    fm = _measure(cropped)
    c = checks.check_framing_side(fm.face, fm.image_width, T)
    assert c.level == "fail" and "centre" in c.message
    assert checks.check_framing_side(fx.face, fx.image.shape[1], T).level == "pass"


def test_head_side_touch_counts_head_rows_only_and_solid_hair_only():
    from engine.pipeline import head_side_touch

    alpha = np.zeros((1000, 800), np.float32)
    alpha[100:800, 200:600] = 1.0                    # head (top 100, chin 800), clear of both sides
    alpha[800:1000, 600:] = 1.0                      # long hair on the shoulder, below the chin
    assert head_side_touch(alpha, top_y=100, eye_y=400, chin_y=800) == {"left": 0.0, "right": 0.0}
    alpha[300:700, 600:] = 0.3                       # thin wisps (alpha < 0.5) do not count
    assert head_side_touch(alpha, top_y=100, eye_y=400, chin_y=800)["right"] == 0.0
    alpha[500:700, 600:] = 1.0                       # solid hair on 200 of the 700 head rows
    some = head_side_touch(alpha, top_y=100, eye_y=400, chin_y=800)
    assert some["right"] == pytest.approx(200 / 700, abs=1e-4)
    assert checks.check_head_touches_side(some, 0.5, T).level == "pass"   # under the share limit
    alpha[150:700, 600:] = 1.0                       # head / hair off the side for most of the head
    most = head_side_touch(alpha, top_y=100, eye_y=400, chin_y=800)
    assert most["right"] > T["head_side_touch_max"]
    assert checks.check_head_touches_side(most, 0.5, T).level == "warn"   # face clear: hair only


def test_head_touches_side_face_fails_hair_only_warns():
    margin = T["head_side_face_margin_min"]
    lots_of_hair = {"left": 0.0, "right": T["head_side_touch_max"] + 0.2}
    no_hair = {"left": 0.0, "right": 0.0}
    # Face outline at (or past) the side: fail, whatever the hair does.
    c = checks.check_head_touches_side(no_hair, margin / 2, T)
    assert c.level == "fail" and "face" in c.message
    assert checks.check_head_touches_side(lots_of_hair, -0.1, T).level == "fail"
    # Face clear, hair over the share limit: warn with the hair message.
    c = checks.check_head_touches_side(lots_of_hair, margin + 0.3, T)
    assert c.level == "warn"
    assert c.message == "Some of your hair is cut off at the side — tie it back for a cleaner photo."
    assert c.value["face_gap"] == pytest.approx(margin + 0.3, abs=1e-3)
    # Neither: pass. Face gap unknown (None): judged on the hair alone.
    assert checks.check_head_touches_side(no_hair, margin + 0.3, T).level == "pass"
    assert checks.check_head_touches_side(lots_of_hair, None, T).level == "warn"


@needs_photo
def test_fixture_head_does_not_touch_the_sides(fx):
    from engine.pipeline import process_document

    for slug, doc in RULES.items():
        r = process_document(fx.analysis, doc)
        c = next((c for c in r.quality if c.id == "head_touches_side"), None)
        assert c is None or c.level == "pass", (slug, c)


@needs_photo
def test_hair_out_to_the_side_warns_head_touches_side(fx):
    """A bun / hair sticking out sideways at eye level (like eval tilted_smile on the EU
    visa): the crop sizes the head by height, so it runs off the output's right edge.
    The face itself is still inside, so it is a warning, not a fail."""
    from engine.pipeline import process_document

    a, f = fx.analysis, fx.face
    alpha = a.bg.alpha.copy()
    x_face_right = int(f.box.x + f.box.width)
    # hair out to the right from the top of the head down to the chin
    alpha[a.head.hair_top_y:int(f.key_points.chin.y), x_face_right:] = 1.0
    bun = dataclasses.replace(a, bg=dataclasses.replace(a.bg, alpha=alpha))
    r = process_document(bun, RULES["eu-schengen-visa"])
    c = next(c for c in r.quality if c.id == "head_touches_side")
    assert c.level == "warn" and c.value["right"] > 0.8 and "hair is cut off" in c.message


@needs_photo
def test_head_cut_off_at_the_top_fails_framing(fx):
    from engine.head import measure_head_top

    top = fx.analysis.head.hair_top_y + 25            # cut through the hair
    fm = _measure(fx.image[top:])
    head = measure_head_top(fx.analysis.bg.alpha[top:], fm.face)
    c = checks.check_framing_top(head)
    assert c.level == "fail" and "space above your head" in c.message
    assert checks.check_framing_top(fx.analysis.head).level == "pass"


@needs_photo
def test_closed_eyes_fail(fx):
    lm = list(fx.face.landmarks)
    for eye in (checks.EYE_LEFT, checks.EYE_RIGHT):   # upper lid down onto the lower lid
        for up, lo in zip(eye["upper"], eye["lower"]):
            lm[up] = lm[lo]
    c = checks.check_eyes_open(_with(fx.face, lm), T)
    assert c.level == "fail" and c.value["ear"] < 0.05
    assert checks.check_eyes_open(_with(fx.face, lm), T, relaxed=True).level == "warn"  # baby


def _ear_scaled(face, factor):
    """Landmarks with every lid gap scaled by `factor` (EAR scales the same)."""
    lm = list(face.landmarks)
    for eye in (checks.EYE_LEFT, checks.EYE_RIGHT):
        for up, lo in zip(eye["upper"], eye["lower"]):
            u, l = np.array(lm[up]), np.array(lm[lo])
            mid = (u + l) / 2
            lm[up], lm[lo] = tuple(mid + (u - mid) * factor), tuple(mid + (l - mid) * factor)
    return lm


@needs_photo
def test_half_closed_eyes_need_the_combined_signals(fx):
    """Like eval eyes_half: blink alone (~0.4) is not enough to fail, but narrowed lids plus
    that blink score is."""
    ear0 = checks.eye_aspect_ratio(fx.face, checks.EYE_LEFT)
    wide = _ear_scaled(fx.face, 0.30 / ear0)
    narrow = _ear_scaled(fx.face, 0.14 / ear0)
    half_blink = dict(eyeBlinkLeft=0.37, eyeBlinkRight=0.44, eyeLookDownLeft=0.1, eyeLookDownRight=0.1)
    assert checks.check_eyes_open(_with(fx.face, wide, **half_blink), T).level == "warn"
    assert checks.check_eyes_open(_with(fx.face, narrow, **half_blink), T).level == "fail"
    looking_down = dict(eyeBlinkLeft=0.1, eyeBlinkRight=0.1, eyeLookDownLeft=0.6, eyeLookDownRight=0.6)
    assert checks.check_eyes_open(_with(fx.face, narrow, **looking_down), T).level == "fail"


@needs_photo
def test_gaze_off_centre_fails(fx):
    lm = list(fx.face.landmarks)
    shift = 0.25 * _eye_width(fx.face)
    for i in (checks.IRIS_LEFT, checks.IRIS_RIGHT):
        x, y, z = lm[i]
        lm[i] = (x + shift, y, z)
    c = checks.check_gaze(_with(fx.face, lm), T)
    assert c.level == "fail" and c.value > 0.2


@needs_photo
def test_smile_fails_for_adults_and_is_relaxed_for_babies(fx):
    doc = RULES["in-passport"]
    smiling = _with(fx.face, mouthSmileLeft=0.95, mouthSmileRight=0.95)
    adult = checks.check_expression(smiling, doc.expression, T)
    assert adult.level == "fail" and "no smile" in adult.message
    baby = checks.check_expression(smiling, doc.expression, T,
                                   relaxed="expression_relaxed" in relaxations(doc, "under_1"))
    assert baby.level == "warn"


@needs_photo
def test_open_mouth_fails(fx):
    lm = list(fx.face.landmarks)
    kp = fx.face.key_points
    d = kp.chin.y - (kp.left_eye.y + kp.right_eye.y) / 2
    x, y, z = lm[checks.LOWER_LIP_INNER]
    lm[checks.LOWER_LIP_INNER] = (x, y + 0.15 * d, z)
    c = checks.check_expression(_with(fx.face, lm), RULES["in-passport"].expression, T)
    assert c.level == "fail" and "Close your mouth" in c.message


def _paint(image, region, rgb=(245, 245, 245)):
    out = image.copy()
    out[region] = rgb
    return out


@needs_photo
def test_white_top_on_white_warns(fx):
    a, f = fx.analysis, fx.face
    rows = np.arange(fx.image.shape[0])[:, None]
    clothes = (a.bg.alpha > 0.5) & (rows > f.key_points.chin.y + 0.1 * f.box.height)
    white_top = _paint(fx.image, clothes)
    c = checks.check_contrast(white_top, a.bg.alpha, f, "#FFFFFF", T)
    assert c.level == "warn" and "darker" in c.message and c.value["clothes"] >= T["contrast_share_warn"]
    assert checks.check_contrast(fx.image, a.bg.alpha, f, "#FFFFFF", T).level == "pass"


@needs_photo
def test_white_head_covering_only_warns(fx):
    """CLAUDE.md rule 6: a white hijab on a white background must not FAIL the photo."""
    a, f = fx.analysis, fx.face
    rows = np.arange(fx.image.shape[0])[:, None]
    eye_y = (f.key_points.left_eye.y + f.key_points.right_eye.y) / 2
    covering = (a.bg.alpha > 0.5) & (rows < eye_y) & ~checks.face_hull_mask(fx.image.shape, f).astype(bool)
    analysis = dataclasses.replace(a, image=_paint(fx.image, covering))
    got = _levels(checks.run_checks(analysis, RULES["ae-visa"]))
    assert got["contrast"] == "warn"
    assert "fail" not in got.values(), got


# ------------------------------------------------------------ CLI and script


@needs_photo
def test_cli_check_prints_a_table(fx, monkeypatch, capsys, tmp_path):
    from engine import pipeline
    from engine.cli import main

    monkeypatch.setattr(pipeline, "analyse", lambda image, model=None: fx.analysis)
    out = tmp_path / "checks.png"
    assert main(["check", str(FIXTURE), "--doc", "in-passport", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "eyes_open" in text and "verdict:" in text and out.exists()
    assert main(["check", str(FIXTURE), "--doc", "us-passport"]) == 1      # background fails
    assert "can't change or remove the background" in capsys.readouterr().out


@needs_photo
def test_check_all_script(fx, monkeypatch, capsys, tmp_path):
    spec = importlib.util.spec_from_file_location("check_all", Path(__file__).parent.parent / "scripts" / "check_all.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "analyse", lambda image: fx.analysis)
    folder = tmp_path / "photos"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(FIXTURE.read_bytes())
    (folder / "notes.txt").write_text("not a photo")
    csv_path = tmp_path / "out.csv"
    assert mod.main([str(folder), "--doc", "us-passport", "--csv", str(csv_path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and lines[1].startswith("a.jpg") and "FAIL" in lines[1] and "background" in lines[1]
    assert "background" in csv_path.read_text(encoding="utf-8")


# ------------------------------------------------------------ background on a real face


def _on_background(fx, hex_colour):
    """The fixture person cut out and placed on a plain colour: a synthetic photo with a
    perfectly plain background (same face, same mask)."""
    from engine.background import composite

    a = fx.analysis
    return dataclasses.replace(a, image=composite(a.image, a.bg.alpha, a.foreground, hex_colour))


@needs_photo
@pytest.mark.parametrize("slug", ["us-passport", "ca-passport"])
def test_plain_white_background_passes_navy_fails(fx, slug):
    """us-passport: the crop fits, so the output's crop box is checked. ca-passport: the crop
    is refused on the fixture (TOO_TIGHT in test_pipeline), so the source photo around the
    person is checked instead: the background verdict must not depend on the crop."""
    from engine.pipeline import process_document

    white = process_document(_on_background(fx, "#FFFFFF"), RULES[slug])
    assert (slug == "ca-passport") == bool(white.failures)            # refused only for Canada
    bg = next(c for c in white.quality if c.id == "background")
    assert bg.level == "pass", bg.value
    navy = process_document(_on_background(fx, "#1F2A44"), RULES[slug])
    bg = next(c for c in navy.quality if c.id == "background")
    assert bg.level == "fail" and bg.value["families"] == []


# ------------------------------------------------------------ messages shown once


def test_problems_lists_each_check_id_once():
    from engine.pipeline import OutputReport, ProcessResult

    move = Check("crop_space_top", "fail", 20, 0, "Move back so there is space above your head.")
    face = Check("one_face", "fail", 2, 1, "Retake")
    r = ProcessResult("x", ok=False, failures=[move, move],             # print + digital
                      quality=[Check("contrast", "warn", 0.6, 0.4, "Wear darker clothing."), face])
    r.reports = [OutputReport(o, "print", True, None, [face, Check("face_centred", "pass", 0, 0.03, "")], {})
                 for o in ("print", "digital")]
    got = r.problems()
    assert [c.id for c in got] == ["contrast", "one_face", "crop_space_top"]
    assert [m["id"] for m in r.report()["messages"]] == ["contrast", "one_face", "crop_space_top"]


# ------------------------------------------------------------ eval photos (regression)
# eval/photos is gitignored (real faces), so these run only where the photos exist.

EVAL = Path(__file__).resolve().parent.parent / "eval" / "photos"
needs_eval = pytest.mark.skipif(
    not all((EVAL / f"{n}.jpg").exists() for n in ("classroom", "eyes_half", "eyes_closed", "perfect", "tilted_smile", "dark_blue"))
    or not config.FACE_LANDMARKER_MODEL.exists(),
    reason="needs backend/eval/photos (gitignored) and the models",
)


@pytest.fixture(scope="module")
def eval_runs():
    """Analyse each eval photo once (~3 s each)."""
    from engine.image_io import load_image
    from engine.pipeline import analyse

    return {n: analyse(load_image(EVAL / f"{n}.jpg"))
            for n in ("classroom", "eyes_half", "eyes_closed", "perfect", "tilted_smile", "dark_blue")}


def _quality(eval_runs, name, slug, check_id):
    from engine.pipeline import process_document

    r = process_document(eval_runs[name], RULES[slug])
    return next(c for c in r.quality if c.id == check_id)


@needs_eval
@pytest.mark.parametrize("name, level", [("classroom", "pass"), ("eyes_half", "pass"), ("eyes_closed", "pass"),
                                         ("perfect", "pass"), ("tilted_smile", "warn"), ("dark_blue", "warn")])
def test_eval_head_touches_side_eu(eval_runs, name, level):
    c = _quality(eval_runs, name, "eu-schengen-visa", "head_touches_side")
    assert c.level == level, c.value


@needs_eval
def test_eval_hair_only_does_not_fail_the_photo(eval_runs):
    """dark_blue fails on resolution alone; tilted_smile still fails (on pose)."""
    from engine.pipeline import process_document

    r = process_document(eval_runs["dark_blue"], RULES["eu-schengen-visa"])
    assert [c.id for c in r.problems() if c.level == "fail"] == ["resolution"]
    r = process_document(eval_runs["tilted_smile"], RULES["eu-schengen-visa"])
    assert r.verdict == "fail" and "pose" in [c.id for c in r.problems() if c.level == "fail"]


@needs_eval
@pytest.mark.parametrize("name, slug, level", [("perfect", "us-passport", "pass"), ("perfect", "ca-passport", "pass"),
                                               ("dark_blue", "us-passport", "fail")])
def test_eval_background(eval_runs, name, slug, level):
    c = _quality(eval_runs, name, slug, "background")
    assert c.level == level, c.value

# ------------------------------------------------------------ eval variants (regression)
# Made by scripts/make_variants.py into eval/variants (gitignored): run only where they exist.

VARIANTS = EVAL.parent / "variants"
needs_variants = pytest.mark.skipif(
    not all((VARIANTS / f"{n}.jpg").exists() for n in ("classroom__dark", "perfect__blurred", "classroom__blurred"))
    or not config.FACE_LANDMARKER_MODEL.exists(),
    reason="needs backend/eval/variants (run scripts/make_variants.py) and the models",
)


@needs_variants
@pytest.mark.parametrize("name, level", [("classroom__dark", "pass"), ("perfect__blurred", "fail"),
                                         ("classroom__blurred", "fail")])
def test_eval_variant_sharpness(name, level):
    """A darkened photo is not called blurry; a blurred one still fails (part 6b)."""
    from engine.face import measure_face, refine_face
    from engine.image_io import load_image

    image = load_image(VARIANTS / f"{name}.jpg")
    face = refine_face(image, measure_face(image)).face
    c = checks.check_sharpness(image, face, T)
    assert c.level == level, c.value


@needs_variants
def test_eval_lowres_reports_resolution_when_crop_is_refused():
    """us-passport refuses the crop on perfect (no room around the head) but must still say
    the photo is too low-resolution, so every reason is reported at once (part 6b)."""
    from engine.image_io import load_image
    from engine.pipeline import analyse, process_document

    r = process_document(analyse(load_image(VARIANTS / "perfect__lowres.jpg")), RULES["us-passport"])
    failed = {c.id for c in r.problems() if c.level == "fail"}
    assert "resolution" in failed and any(i.startswith("crop_space") for i in failed), failed
