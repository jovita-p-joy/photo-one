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


def draw_output_debug(rgb: np.ndarray, measured: dict, height_pct: tuple[float, float]) -> np.ndarray:
    """The final output with the verify step's measurements drawn on it.

    measured: from pipeline verify: top_y, chin_y, eye_y, eye_x, head_pct (output px).
    Shaded band = where the head top may be for the head size to be allowed: between
    chin - max% and chin - min% of the output height. The green head-top line must lie in it.
    """
    out = rgb.copy()
    h, w = out.shape[:2]
    scale = max(0.5, min(w, h) / 1000)
    thick = max(1, int(round(2 * scale)))
    small = scale * 0.6
    chin = measured["chin_y"]
    lo, hi = height_pct
    band_top, band_bottom = chin - hi / 100 * h, chin - lo / 100 * h
    y0, y1 = int(round(max(band_top, 0))), int(round(min(band_bottom, h)))
    if y1 > y0:
        # 35 % green tint over the band, so the photo stays visible under it.
        region = out[y0:y1].astype(np.float32)
        out[y0:y1] = np.clip(region * 0.65 + np.array(GREEN, np.float32) * 0.35, 0, 255).astype(np.uint8)

    def hline(y: float, colour, label: str) -> None:
        yi = int(round(min(max(y, 0), h - 1)))
        cv2.line(out, (0, yi), (w - 1, yi), colour, thick, cv2.LINE_AA)
        cv2.putText(out, label, (w - int(200 * scale), max(yi - 6, int(20 * scale))), FONT, small,
                    colour, max(1, thick - 1), cv2.LINE_AA)

    hline(measured["top_y"], GREEN if measured.get("head_ok") else RED, "head top")
    hline(measured["eye_y"], YELLOW, "eyes")
    hline(chin, CYAN, "chin")
    cx = int(round(w / 2))  # centre line, to see whether the face is centred
    cv2.line(out, (cx, 0), (cx, h - 1), GREY, max(1, thick - 1), cv2.LINE_AA)
    _text_panel(out, [
        f"head {measured['head_pct']:.1f}%  allowed {lo:g}-{hi:g}%",
        f"top: {measured['top_source']}",
    ], scale * 0.8, thick)
    return out


LEVEL_COLOURS = {"pass": GREEN, "warn": (255, 160, 0), "fail": RED}


def _short(v) -> str:
    """Compact text for a check's value or threshold."""
    if isinstance(v, dict):
        return " ".join(f"{k}={_short(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return "[" + ",".join(_short(x) for x in v) + "]"
    if isinstance(v, float):
        return f"{v:.3g}"
    return str(v)


def draw_checks_debug(photo: np.ndarray, checks, verdict: str, status: str = "") -> np.ndarray:
    """The photo on the left; on the right one line per quality check: a coloured dot
    (green pass / amber warn / red fail), the id, and value vs threshold. Verdict on top.
    The message is printed under each non-pass check."""
    panel_h = 1000
    s = panel_h / photo.shape[0]
    left = cv2.resize(photo, (max(1, round(photo.shape[1] * s)), panel_h), interpolation=cv2.INTER_AREA)
    lines: list[tuple[str, tuple, str | None]] = []   # (text, dot colour, sub-line)
    for c in checks:
        # OpenCV's built-in fonts are ASCII only: swap the dash and apostrophe used in messages.
        sub = (c.message.replace("—", "-").replace("’", "'")
               if c.level != "pass" and c.message else None)
        lines.append((f"{c.id}: {_short(c.value)}  (limit {_short(c.threshold)})", LEVEL_COLOURS[c.level], sub))
    scale, thick = 0.55, 1
    line_h = 30
    panel_w = 1150
    panel = np.full((panel_h, panel_w, 3), 255, np.uint8)
    head = f"verdict: {verdict.upper()}" + (f"   status: {status}" if status else "")
    cv2.putText(panel, head, (20, 40), FONT, 0.9, LEVEL_COLOURS.get(verdict, BLACK), 2, cv2.LINE_AA)
    y = 85
    for text, colour, sub in lines:
        if y > panel_h - 10:
            break
        cv2.circle(panel, (30, y - 6), 9, colour, -1, cv2.LINE_AA)
        cv2.putText(panel, text[:125], (50, y), FONT, scale, BLACK, thick, cv2.LINE_AA)
        y += line_h
        if sub:
            cv2.putText(panel, sub[:140], (50, y - 6), FONT, scale * 0.85, (90, 90, 90), thick, cv2.LINE_AA)
            y += line_h - 4
    return np.hstack([left, panel])


def draw_head_debug(composited: np.ndarray, face: FaceMeasurement, head, bg) -> np.ndarray:
    """Horizontal lines for hair top, crown estimate, eye line and chin on the cut-out photo,
    plus the crop box the model ran on and the quality flags.

    head: engine.head.HeadTop, bg: engine.background.BackgroundResult (not imported here
    at module level to keep debug.py free of the onnxruntime/pymatting imports).
    """
    out = composited.copy()
    h, w = out.shape[:2]
    scale = max(0.5, min(w, h) / 1000)
    thick = max(1, int(round(2 * scale)))
    small = scale * 0.6

    b = bg.crop_box
    cv2.rectangle(out, (int(b.x), int(b.y)), (int(b.x + b.width) - 1, int(b.y + b.height) - 1), GREY, thick)

    kp = face.face.key_points
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2

    def hline(y: float, colour, label: str, below: bool = False) -> None:
        yi = int(round(min(max(y, 0), h - 1)))  # clamp so an above-image crown is still visible
        cv2.line(out, (0, yi), (w - 1, yi), colour, thick, cv2.LINE_AA)
        # Label above the line, or below it (used for the crown, which is often right next
        # to the hair-top line, so the two labels don't overprint each other).
        ty = yi + int(24 * scale) if below else max(yi - 6, int(20 * scale))
        cv2.putText(out, label, (w - int(260 * scale), ty), FONT, small, colour, max(1, thick - 1), cv2.LINE_AA)

    if head.hair_top_y is not None:
        hline(head.hair_top_y, GREEN, "hair top")
    hline(head.crown_y, RED, "crown est" + (" (above image)" if head.crown_y < 0 else ""), below=True)
    # The crown point itself, joined to the eye midpoint: shows the face's own up axis.
    if 0 <= head.crown_y < h:
        crown = (int(round(head.crown_x)), int(round(head.crown_y)))
        eyes = (int(round((kp.left_eye.x + kp.right_eye.x) / 2)), int(round(eye_y)))
        cv2.line(out, eyes, crown, RED, thick, cv2.LINE_AA)
        cv2.circle(out, crown, max(3, int(round(6 * scale))), RED, -1, cv2.LINE_AA)
    hline(eye_y, YELLOW, "eyes")
    hline(kp.chin.y, CYAN, "chin")

    f = bg.flags
    lines = [
        f"model {bg.model}",
        f"head top: {head.source}  conf {head.confidence:.2f}" + ("  CUT OFF" if head.cut_off else ""),
        f"uncertain edge {f.uncertain_edge_frac:.1%}  removed blobs {f.removed_blob_frac:.1%}",
        f"face fg {f.face_fg_frac:.1%}  touches top {f.touches_top}  crop top {f.touches_crop_top}",
    ]
    _text_panel(out, lines, scale, thick)
    return out
