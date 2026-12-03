"""Face measurement with MediaPipe Face Landmarker.

measure_face(image) finds faces in an RGB image and returns, for the main face:
box, all 478 landmarks in pixels, named key points, head pose and blendshape scores.
Pure engine code: no web imports. Later parts use these numbers to crop and check photos.

Conventions (for a normal, non-mirrored photo):
- "left"/"right" key points mean the SUBJECT's left/right. The subject's left eye
  therefore appears on the RIGHT side of the image.
- Image coordinates: x to the right, y DOWN, in pixels.
- Pose angles in degrees:
    roll  > 0  face rotated counter-clockwise in the image
    yaw   > 0  face turned towards the image's right side
    pitch > 0  chin up (face tilted back)
"""
from __future__ import annotations

import math
import os
import sys
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from engine import config

# MediaPipe face-mesh landmark numbers we use (out of 478; 468-477 are the irises).
IRIS_CENTER_RIGHT = 468  # subject's right eye (image left)
IRIS_CENTER_LEFT = 473   # subject's left eye (image right)
CHIN = 152
FOREHEAD_TOP = 10        # top of the face mesh, near the hairline (NOT the top of the head)
FACE_EDGE_RIGHT = 234    # subject's right cheek edge (image left)
FACE_EDGE_LEFT = 454     # subject's left cheek edge (image right)
NOSE_TIP = 1
UPPER_LIP_INNER = 13
LOWER_LIP_INNER = 14

NO_FACE_REASON = (
    "No face found. Make sure your whole face is in the photo, facing the camera, and well lit."
)


class ModelNotFoundError(FileNotFoundError):
    """The MediaPipe model file has not been downloaded."""


# ---------------------------------------------------------------- result types


@dataclass(frozen=True)
class Point:
    x: float
    y: float


@dataclass(frozen=True)
class Box:
    x: float  # left
    y: float  # top
    width: float
    height: float

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass(frozen=True)
class KeyPoints:
    left_eye: Point          # centre of the subject's left iris
    right_eye: Point         # centre of the subject's right iris
    chin: Point
    forehead_top: Point
    left_face_edge: Point
    right_face_edge: Point
    nose_tip: Point
    mouth_center: Point


@dataclass(frozen=True)
class Pose:
    yaw: float
    pitch: float
    roll: float              # the roll we use = roll_eyes (see roll_source)
    roll_eyes: float         # from the line between the two iris centres, in pixels
    roll_matrix: float       # from MediaPipe's 3-D facial transformation matrix
    roll_source: str = "eye_line"


@dataclass(frozen=True)
class FaceData:
    box: Box
    key_points: KeyPoints
    pose: Pose
    blendshapes: dict[str, float]                       # all 52 scores, 0-1
    landmarks: list[tuple[float, float, float]] = field(repr=False)  # 478 x (x, y, z) px


@dataclass(frozen=True)
class FaceMeasurement:
    face_count: int
    image_width: int
    image_height: int
    face: FaceData | None = None        # the main (largest) face
    all_boxes: list[Box] = field(default_factory=list)
    reason: str | None = None           # why there is no result, for the customer

    def to_dict(self, include_landmarks: bool = False) -> dict:
        d = asdict(self)
        if d["face"] is not None and not include_landmarks:
            d["face"]["landmark_count"] = len(d["face"].pop("landmarks"))
        return d


# ------------------------------------------------------- the shared landmarker

_landmarker = None
_create_lock = threading.Lock()
# One landmarker object must not run two detections at the same time
# (e.g. two API requests in parallel threads), so detect() is serialised.
_detect_lock = threading.Lock()


@contextmanager
def _native_stderr_silenced(enabled: bool = True):
    """Send everything written to the process's stderr (file descriptor 2) to the null
    device for the duration of the block.

    MediaPipe's C++ code prints harmless start-up notices straight to fd 2 (e.g. "Feedback
    manager requires a model with a single signature inference"), bypassing Python, and it
    ignores GLOG_minloglevel (measured). All of them appear while the landmarker is created,
    none per photo, so only creation is wrapped. An error still raises a normal Python
    exception, which is reported after stderr is restored.
    """
    if not enabled:
        yield
        return
    sys.stderr.flush()
    saved = os.dup(2)
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, 2)
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(devnull)


def get_landmarker(model_path: Path | str = config.FACE_LANDMARKER_MODEL):
    """Create the FaceLandmarker on first use and reuse it afterwards.

    Loading the model takes a noticeable fraction of a second, so doing it per photo
    would make every request slow.
    """
    global _landmarker
    if _landmarker is not None:
        return _landmarker
    with _create_lock:
        if _landmarker is None:  # another thread may have created it while we waited
            model_path = Path(model_path)
            if not model_path.exists():
                raise ModelNotFoundError(
                    f"Face model not found at {model_path}. "
                    "Run: python scripts/download_models.py (from backend/)"
                )
            # Imported here so that importing engine.face stays cheap.
            from mediapipe.tasks.python import BaseOptions, vision

            options = vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model_path)),
                running_mode=vision.RunningMode.IMAGE,
                num_faces=config.MAX_FACES,
                min_face_detection_confidence=config.MIN_FACE_DETECTION_CONFIDENCE,
                min_face_presence_confidence=config.MIN_FACE_PRESENCE_CONFIDENCE,
                min_tracking_confidence=config.MIN_TRACKING_CONFIDENCE,
                output_face_blendshapes=True,
                output_facial_transformation_matrixes=True,
            )
            with _native_stderr_silenced(config.SILENCE_MEDIAPIPE_STARTUP_LOG):
                _landmarker = vision.FaceLandmarker.create_from_options(options)
    return _landmarker


# ------------------------------------------------------------------ pose maths


def roll_from_eyes(right_eye: Point, left_eye: Point) -> float:
    """Roll in degrees from the line joining the two iris centres.

    right_eye is the subject's right (image left), left_eye the subject's left
    (image right). Image y points down, so when the face turns counter-clockwise
    the image-right eye moves UP (dy < 0); the minus sign makes that positive.
    """
    dx = left_eye.x - right_eye.x
    dy = left_eye.y - right_eye.y
    return -math.degrees(math.atan2(dy, dx))


def pose_from_matrix(matrix: np.ndarray) -> tuple[float, float, float]:
    """(yaw, pitch, roll) in degrees from MediaPipe's 4x4 facial transformation matrix.

    The matrix places MediaPipe's canonical 3-D face in camera space
    (x right, y UP, z towards the viewer). Its top-left 3x3 part is the head's rotation
    (times a scale factor, which we divide out per column).
    - Column 2 is where the face's "forward" direction (out of the nose) points:
      sideways = yaw, up/down = pitch.
    - Column 0 is the face's left-right axis: its tilt in the image plane = roll.
    """
    r = np.asarray(matrix, dtype=float)[:3, :3]
    r = r / np.linalg.norm(r, axis=0)  # remove scale
    fx, fy, fz = r[:, 2]
    yaw = math.degrees(math.atan2(fx, fz))
    pitch = math.degrees(math.atan2(fy, math.hypot(fx, fz)))
    roll = math.degrees(math.atan2(r[1, 0], r[0, 0]))
    return yaw, pitch, roll


# ------------------------------------------------------------------ measuring


def _box_from_landmarks(pts: list[tuple[float, float, float]], w: int, h: int) -> Box:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    # Clamp to the image: landmarks of a face at the edge can fall slightly outside.
    x0, x1 = max(0.0, min(xs)), min(float(w), max(xs))
    y0, y1 = max(0.0, min(ys)), min(float(h), max(ys))
    return Box(x0, y0, x1 - x0, y1 - y0)


def measure_face(image: np.ndarray) -> FaceMeasurement:
    """Measure the face(s) in an RGB uint8 image (H x W x 3), e.g. from load_image()."""
    if image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
        raise ValueError(f"expected an RGB uint8 image (H, W, 3), got {image.shape} {image.dtype}")
    import mediapipe as mp

    h, w = image.shape[:2]
    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(image))
    landmarker = get_landmarker()
    with _detect_lock:
        result = landmarker.detect(mp_image)

    if not result.face_landmarks:
        return FaceMeasurement(face_count=0, image_width=w, image_height=h, reason=NO_FACE_REASON)

    # MediaPipe gives x, y as 0-1 fractions of the image size. z is depth on roughly
    # the same scale as x, so it is multiplied by the width as well.
    faces_px = [
        [(p.x * w, p.y * h, p.z * w) for p in face] for face in result.face_landmarks
    ]
    boxes = [_box_from_landmarks(pts, w, h) for pts in faces_px]
    main = max(range(len(boxes)), key=lambda i: boxes[i].area)  # largest face = the customer
    pts = faces_px[main]

    def pt(i: int) -> Point:
        return Point(pts[i][0], pts[i][1])

    upper, lower = pt(UPPER_LIP_INNER), pt(LOWER_LIP_INNER)
    kp = KeyPoints(
        left_eye=pt(IRIS_CENTER_LEFT),
        right_eye=pt(IRIS_CENTER_RIGHT),
        chin=pt(CHIN),
        forehead_top=pt(FOREHEAD_TOP),
        left_face_edge=pt(FACE_EDGE_LEFT),
        right_face_edge=pt(FACE_EDGE_RIGHT),
        nose_tip=pt(NOSE_TIP),
        mouth_center=Point((upper.x + lower.x) / 2, (upper.y + lower.y) / 2),
    )

    yaw, pitch, roll_matrix = pose_from_matrix(np.array(result.facial_transformation_matrixes[main]))
    roll_eyes = roll_from_eyes(kp.right_eye, kp.left_eye)
    pose = Pose(yaw=yaw, pitch=pitch, roll=roll_eyes, roll_eyes=roll_eyes, roll_matrix=roll_matrix)

    blendshapes = {c.category_name: float(c.score) for c in result.face_blendshapes[main]}

    return FaceMeasurement(
        face_count=len(faces_px),
        image_width=w,
        image_height=h,
        face=FaceData(box=boxes[main], key_points=kp, pose=pose, blendshapes=blendshapes, landmarks=pts),
        all_boxes=boxes,
    )


def _shift_face(face: FaceData, dx: float, dy: float) -> FaceData:
    """The same face with every point moved by (dx, dy): crop coordinates -> photo coordinates."""
    def mv(p: Point) -> Point:
        return Point(p.x + dx, p.y + dy)

    kp = KeyPoints(**{k: mv(v) for k, v in vars(face.key_points).items()})
    b = face.box
    return FaceData(
        box=Box(b.x + dx, b.y + dy, b.width, b.height),
        key_points=kp,
        pose=face.pose,  # angles do not change with a shift
        blendshapes=face.blendshapes,
        landmarks=[(x + dx, y + dy, z) for x, y, z in face.landmarks],
    )


def refine_face(image: np.ndarray, first: FaceMeasurement) -> FaceMeasurement:
    """Measure the main face again on a portrait crop around it; points in photo coordinates.

    Why: on a wide photo (e.g. 16:9 webcam) MediaPipe put the chin ~4 % of the eye-to-chin
    distance too high, while on any crop framed like a passport photo it landed on the chin
    edge (measured; see DECISIONS.md). Cropping needs the chin, and the verify step measures
    the finished (portrait) photo, so both now see the face framed the same way.
    face_count and all_boxes stay from the full photo: other people in it still count.
    If the crop finds no face, the first measurement is returned unchanged.
    """
    if first.face is None:
        return first
    kp = first.face.key_points
    ex, ey = (kp.left_eye.x + kp.right_eye.x) / 2, (kp.left_eye.y + kp.right_eye.y) / 2
    d = max(abs(kp.chin.y - ey), 1.0)
    half_h = config.FACE_REFINE_HALF_HEIGHT_D * d
    half_w = half_h * config.FACE_REFINE_ASPECT
    h, w = image.shape[:2]
    # Clamped to the photo (no padding): the shift back to photo coordinates stays exact.
    x0, x1 = max(0, int(ex - half_w)), min(w, int(ex + half_w))
    y0, y1 = max(0, int(ey - half_h)), min(h, int(ey + half_h))
    again = measure_face(np.ascontiguousarray(image[y0:y1, x0:x1]))
    if again.face is None:
        return first
    return FaceMeasurement(
        face_count=first.face_count,
        image_width=first.image_width,
        image_height=first.image_height,
        face=_shift_face(again.face, x0, y0),
        all_boxes=first.all_boxes,
    )
