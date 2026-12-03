"""Tests for engine/face.py on a real front-facing photo.

Needs the MediaPipe model (python scripts/download_models.py) and the gitignored photo
tests/fixtures/face_front.jpg (see tests/fixtures/README.md). Skipped if either is missing.
"""
from pathlib import Path

import cv2
import numpy as np
import pytest

from engine import config
from engine.face import NO_FACE_REASON, get_landmarker, measure_face
from engine.image_io import load_image

FIXTURE = Path(__file__).parent / "fixtures" / "face_front.jpg"

pytestmark = [
    pytest.mark.skipif(
        not config.FACE_LANDMARKER_MODEL.exists(),
        reason="MediaPipe model missing: run `python scripts/download_models.py` from backend/",
    ),
    pytest.mark.skipif(
        not FIXTURE.exists(),
        reason=f"Test photo missing: put a front-facing photo at {FIXTURE} (see fixtures/README.md)",
    ),
]

REQUIRED_BLENDSHAPES = [
    "eyeBlinkLeft", "eyeBlinkRight", "jawOpen", "mouthSmileLeft", "mouthSmileRight",
    "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft", "eyeLookOutRight",
    "eyeLookUpLeft", "eyeLookUpRight", "eyeLookDownLeft", "eyeLookDownRight",
]


@pytest.fixture(scope="module")
def image():
    return load_image(FIXTURE)


@pytest.fixture(scope="module")
def front(image):
    # Measured once and shared by the tests below.
    return measure_face(image)


def _rotate(image: np.ndarray, degrees: float) -> np.ndarray:
    """Rotate around the centre; positive = counter-clockwise (OpenCV convention)."""
    h, w = image.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), degrees, 1.0)
    return cv2.warpAffine(image, m, (w, h), borderValue=(255, 255, 255))


def test_one_face_found(front):
    assert front.face_count == 1
    assert front.face is not None
    assert front.reason is None
    assert len(front.face.landmarks) == 478


def test_front_photo_is_level_and_straight(front):
    assert abs(front.face.pose.roll) < 5
    assert abs(front.face.pose.yaw) < 10


def test_roll_uses_eye_line_and_agrees_with_matrix(front):
    pose = front.face.pose
    assert pose.roll_source == "eye_line"
    assert pose.roll == pose.roll_eyes
    assert abs(pose.roll_eyes - pose.roll_matrix) < 3


@pytest.mark.parametrize("degrees", [15, -15])
def test_rotated_photo_gives_matching_roll(image, degrees):
    result = measure_face(_rotate(image, degrees))
    assert result.face_count == 1
    # Same sign as the rotation: counter-clockwise (+) gives positive roll.
    assert result.face.pose.roll == pytest.approx(degrees, abs=4)


def test_blank_image_has_no_face():
    blank = np.full((600, 800, 3), 255, dtype=np.uint8)
    result = measure_face(blank)
    assert result.face_count == 0
    assert result.face is None
    assert result.reason == NO_FACE_REASON


def test_two_faces_side_by_side(image, front):
    # Crop a square around the face, then put two copies next to each other.
    # (Two full-width frames side by side would make each face too small to detect.)
    box = front.face.box
    cx, cy = box.x + box.width / 2, box.y + box.height / 2
    half = int(max(box.width, box.height))
    h, w = image.shape[:2]
    y0, y1 = max(0, int(cy) - half), min(h, int(cy) + half)
    x0, x1 = max(0, int(cx) - half), min(w, int(cx) + half)
    crop = image[y0:y1, x0:x1]
    result = measure_face(np.hstack([crop, crop]))
    assert result.face_count == 2
    assert len(result.all_boxes) == 2


def test_chin_is_below_the_eyes(front):
    kp = front.face.key_points
    assert kp.chin.y > kp.left_eye.y
    assert kp.chin.y > kp.right_eye.y
    assert kp.forehead_top.y < kp.left_eye.y


def test_subject_left_eye_is_on_image_right(front):
    kp = front.face.key_points
    assert kp.left_eye.x > kp.right_eye.x
    assert kp.left_face_edge.x > kp.right_face_edge.x


def test_eyes_are_open(front):
    bs = front.face.blendshapes
    assert bs["eyeBlinkLeft"] < 0.5
    assert bs["eyeBlinkRight"] < 0.5


def test_required_blendshapes_present(front):
    for name in REQUIRED_BLENDSHAPES:
        assert 0.0 <= front.face.blendshapes[name] <= 1.0, name


def test_landmarker_is_created_once(image):
    first = get_landmarker()
    measure_face(image)
    assert get_landmarker() is first


def test_to_dict_leaves_out_landmarks_by_default(front):
    d = front.to_dict()
    assert "landmarks" not in d["face"]
    assert d["face"]["landmark_count"] == 478
    assert len(front.to_dict(include_landmarks=True)["face"]["landmarks"]) == 478


def test_debug_image_draws_on_a_copy(image, front):
    from engine.debug import draw_face_debug

    out = draw_face_debug(image, front)
    assert out.shape == image.shape
    assert not np.array_equal(out, image)      # something was drawn
    assert out is not image


def test_debug_image_with_no_face():
    from engine.debug import draw_face_debug

    blank = np.full((300, 400, 3), 255, dtype=np.uint8)
    out = draw_face_debug(blank, measure_face(blank))
    assert not np.array_equal(out, blank)      # the reason text is written


def test_cli_face(tmp_path, capsys):
    import json

    from engine.cli import main

    debug_png = tmp_path / "debug.png"
    assert main(["face", str(FIXTURE), "--out", str(debug_png)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["face_count"] == 1
    assert "landmarks" not in printed["face"]
    assert set(printed["timing_ms"]) == {"load_image", "load_model", "measure_face"}
    assert debug_png.exists()


def test_rejects_non_rgb_input():
    with pytest.raises(ValueError, match="RGB uint8"):
        measure_face(np.zeros((10, 10), dtype=np.uint8))

def test_native_stderr_silenced_hides_only_inside_block(capfd):
    import os

    from engine.face import _native_stderr_silenced

    with _native_stderr_silenced():
        os.write(2, b"hidden C++ notice\n")   # what MediaPipe's C++ code does
    os.write(2, b"shown\n")
    assert capfd.readouterr().err == "shown\n"
