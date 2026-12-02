"""Debug drawing: overlay face measurements on the photo, for checking by eye."""
from __future__ import annotations

import cv2
import numpy as np

from engine.face import FaceMeasurement, Point

# Colours are RGB because our images are RGB.
GREEN = (0, 200, 0)
GREY = (160, 160, 160)
RED = (230, 30, 30)
YELLOW = (255, 210, 0)
CYAN = (0, 200, 230)
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)

FONT = cv2.FONT_HERSHEY_SIMPLEX


def _ip(p: Point) -> tuple[int, int]:
    return int(round(p.x)), int(round(p.y))


def _text_panel(img: np.ndarray, lines: list[str], scale: float, thick: int) -> None:
    """Write lines of text top-left on a dark background so they are readable on any photo."""
    line_h = int(32 * scale)
    width = max(cv2.getTextSize(t, FONT, scale, thick)[0][0] for t in lines)
    pad = int(10 * scale)
    cv2.rectangle(img, (0, 0), (width + 2 * pad, line_h * len(lines) + 2 * pad), BLACK, -1)
    for i, t in enumerate(lines):
        y = pad + line_h * (i + 1) - int(8 * scale)
        cv2.putText(img, t, (pad, y), FONT, scale, WHITE, thick, cv2.LINE_AA)


def draw_face_debug(image: np.ndarray, result: FaceMeasurement) -> np.ndarray:
    """Return a copy of the RGB image with boxes, key points, eye line and pose/expression text."""
    out = image.copy()
    h, w = out.shape[:2]
    # Sizes scale with the image so the drawing looks the same on small and large photos.
    scale = max(0.5, min(w, h) / 1000)
    thick = max(1, int(round(2 * scale)))
    radius = max(3, int(round(5 * scale)))

    if result.face is None:
        _text_panel(out, [f"faces: {result.face_count}", result.reason or ""], scale, thick)
        return out

    # Every face box in grey, the main face in green.
    for b in result.all_boxes:
        cv2.rectangle(out, (int(b.x), int(b.y)), (int(b.x + b.width), int(b.y + b.height)), GREY, thick)
    b = result.face.box
    cv2.rectangle(out, (int(b.x), int(b.y)), (int(b.x + b.width), int(b.y + b.height)), GREEN, thick)

    kp = result.face.key_points
    # Eye line: if it is not horizontal, the head is rolled.
    cv2.line(out, _ip(kp.right_eye), _ip(kp.left_eye), YELLOW, thick, cv2.LINE_AA)

    points = {
        "L eye": (kp.left_eye, RED),
        "R eye": (kp.right_eye, RED),
        "chin": (kp.chin, CYAN),
        "forehead": (kp.forehead_top, CYAN),
        "L edge": (kp.left_face_edge, YELLOW),
        "R edge": (kp.right_face_edge, YELLOW),
        "nose": (kp.nose_tip, CYAN),
        "mouth": (kp.mouth_center, CYAN),
    }
    small = scale * 0.6
    for label, (p, colour) in points.items():
        cv2.circle(out, _ip(p), radius, colour, -1, cv2.LINE_AA)
        x, y = _ip(p)
        cv2.putText(out, label, (x + radius + 2, y - radius), FONT, small, colour, max(1, thick - 1), cv2.LINE_AA)

    pose = result.face.pose
    bs = result.face.blendshapes
    lines = [
        f"faces: {result.face_count}",
        f"yaw {pose.yaw:+.1f}  pitch {pose.pitch:+.1f}",
        f"roll {pose.roll:+.1f} (eyes)  matrix {pose.roll_matrix:+.1f}",
        f"blink L {bs.get('eyeBlinkLeft', 0):.2f}  R {bs.get('eyeBlinkRight', 0):.2f}",
        f"smile L {bs.get('mouthSmileLeft', 0):.2f}  R {bs.get('mouthSmileRight', 0):.2f}",
        f"jawOpen {bs.get('jawOpen', 0):.2f}",
    ]
    _text_panel(out, lines, scale, thick)
    return out
