"""Structured check results (CLAUDE.md rule 5) and the photo quality checks (part 5).

A Check has a LEVEL: "pass", "warn" (usable, but the customer should know) or "fail" (the
photo must not be used as final). Used by cropping (refusals), the pipeline's verify step and
the quality checks below.

Quality checks: each is a small function on plain inputs (RGB image, FaceData, alpha mask,
numbers) plus `t`, the threshold dict (config.quality_for(document.quality_overrides)), so
tests can call one after only measure_face. run_checks() runs them all for one document.
Every threshold lives in engine/config.py (CLAUDE.md rule 7).

Religious head coverings (CLAUDE.md rule 6): no check here looks at hair or at the top of the
head except framing (which uses the person mask, so a hijab counts as the head) and contrast
(warn only). A covering therefore cannot make a photo fail while the face is visible.

Pure engine code: no web imports.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import cv2
import numpy as np

from engine import config

Level = Literal["pass", "warn", "fail"]
LEVELS: tuple[Level, ...] = ("pass", "warn", "fail")  # in order of severity


@dataclass(frozen=True)
class Check:
    id: str                  # stable machine name, e.g. "head_height_pct"
    level: Level
    value: Any               # what was measured (number, [w, h], text, dict ...)
    threshold: Any           # what it was compared with (number, [min, max], dict ...)
    message: str             # short, friendly; tells the customer what to do

    def __post_init__(self) -> None:
        if self.level not in LEVELS:
            raise ValueError(f"check {self.id}: level must be one of {LEVELS}, got {self.level!r}")

    @property
    def passed(self) -> bool:
        """True unless the check failed (a warning still counts as passed)."""
        return self.level != "fail"

    @classmethod
    def from_bool(cls, id: str, ok: bool, value: Any, threshold: Any, message: str) -> Check:
        """A two-level check (pass or fail), for the crop and verify steps."""
        return cls(id, "pass" if ok else "fail", value, threshold, message)

    def to_dict(self) -> dict:
        return {"id": self.id, "level": self.level, "passed": self.passed,
                "value": self.value, "threshold": self.threshold, "message": self.message}


def all_passed(checks: list[Check]) -> bool:
    return all(c.passed for c in checks)


def verdict(checks: list[Check]) -> Level:
    """The worst level among the checks ("pass" if there are none)."""
    return max((c.level for c in checks), key=LEVELS.index, default="pass")


def _worst(*levels: Level) -> Level:
    return max(levels, key=LEVELS.index)


def _r(x: float, digits: int = 3) -> float:
    return round(float(x), digits)


# --------------------------------------------------------------- landmark numbers
# MediaPipe face-mesh indices. "Right" = the SUBJECT's right eye (image left).
# Per eye: corners (image-left, image-right), and two upper / two lower lid points
# (the standard 6-point eye-aspect-ratio set).
EYE_RIGHT = {"corners": (33, 133), "upper": (160, 158), "lower": (144, 153)}
EYE_LEFT = {"corners": (362, 263), "upper": (385, 387), "lower": (380, 373)}
IRIS_RIGHT, IRIS_LEFT = 468, 473
UPPER_LIP_INNER, LOWER_LIP_INNER = 13, 14

# ------------------------------------------------------------------ relaxations

AGE_GROUPS = ("under_10", "under_6", "under_1")


def relaxations(document, age_group: str | None) -> set[str]:
    """Names of the child relaxations that apply, e.g. {"pose_relaxed"}.

    A baby is also under 6 and under 10, so its age group picks up the rules of every older
    group too. eyes_open_required: false is returned as "eyes_open_relaxed". Flags that no
    check measures yet (hands, toys) are returned but ignored.
    """
    if age_group is None:
        return set()
    if age_group not in AGE_GROUPS:
        raise ValueError(f"age_group must be one of {AGE_GROUPS} or None, got {age_group!r}")
    groups = AGE_GROUPS[: AGE_GROUPS.index(age_group) + 1]  # under_1 -> all three
    out: set[str] = set()
    for g in groups:
        rel = getattr(document.children, g)
        if rel is None:
            continue
        for name, value in rel.model_dump(exclude_none=True).items():
            if name == "eyes_open_required" and value is False:
                out.add("eyes_open_relaxed")
            elif value is True:
                out.add(name)
    return out


def _soften(level: Level, relaxed: bool) -> Level:
    """A relaxed rule never fails: a fail becomes a warning."""
    return "warn" if relaxed and level == "fail" else level


# ------------------------------------------------------------------ helpers


def _pts(face, idx) -> np.ndarray:
    return np.array([face.landmarks[i][:2] for i in idx], float)


def face_hull_mask(shape: tuple[int, int], face) -> np.ndarray:
    """uint8 mask (0/1) of the convex hull of all face landmarks: forehead to chin."""
    hull = cv2.convexHull(np.array([p[:2] for p in face.landmarks], np.float32)).astype(np.int32)
    mask = np.zeros(shape[:2], np.uint8)
    cv2.fillConvexPoly(mask, hull, 1)
    return mask


def luma(rgb: np.ndarray) -> np.ndarray:
    """Brightness 0-255 (BT.601 weights, as in JPEG)."""
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


def to_lab(rgb: np.ndarray) -> np.ndarray:
    """CIELAB float32: L 0-100, a/b about -128..127."""
    return cv2.cvtColor(rgb.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)


def eye_aspect_ratio(face, eye: dict) -> float:
    """(sum of the two lid gaps) / (2 * eye width): ~0.3 open, ~0.1 closed, any photo size."""
    a, b = _pts(face, eye["corners"])
    up, lo = _pts(face, eye["upper"]), _pts(face, eye["lower"])
    width = max(np.linalg.norm(b - a), 1e-6)
    return float(np.linalg.norm(up - lo, axis=1).sum() / (2 * width))


# ------------------------------------------------------------------ the checks


def check_one_face(face_count: int) -> Check:
    if face_count == 1:
        return Check("one_face", "pass", 1, 1, "")
    msg = ("We can't find a face — face the camera with your whole face in the photo."
           if face_count == 0 else
           "Only you should be in the photo — make sure no one else is in the picture.")
    return Check("one_face", "fail", face_count, 1, msg)


def check_pose(pose, edits_allowed: bool, t: dict, relaxed: bool = False) -> Check:
    """Yaw and pitch over the limit fail. Roll: when we may not edit, any visible tilt fails
    (we cannot straighten); when we may, we straighten, and only warn if the tilt is too big
    to fix safely."""
    yaw, pitch, roll = abs(pose.yaw), abs(pose.pitch), abs(pose.roll)
    problems: list[tuple[Level, str]] = []
    if yaw > t["yaw_max_deg"]:
        problems.append(("fail", "Turn to face the camera straight on."))
    if pitch > t["pitch_max_deg"]:
        problems.append(("fail", "Keep your chin level — don't look up or down."))
    roll_limit = t["roll_max_straighten_deg"] if edits_allowed else t["roll_max_no_edit_deg"]
    if roll > roll_limit:
        problems.append(("warn" if edits_allowed else "fail", "Your head is tilted — keep it straight."))
    level = _worst("pass", *(lv for lv, _ in problems))
    msg = " ".join(m for lv, m in problems if lv == level and lv != "pass")
    return Check("pose", _soften(level, relaxed),
                 {"yaw": _r(pose.yaw, 1), "pitch": _r(pose.pitch, 1), "roll": _r(pose.roll, 1)},
                 {"yaw": t["yaw_max_deg"], "pitch": t["pitch_max_deg"], "roll": roll_limit}, msg)


def check_eyes_open(face, t: dict, relaxed: bool = False) -> Check:
    """Three signals, because none is enough alone (see DECISIONS.md):
    EAR (lid geometry), the eyeBlink blendshape and the eyeLookDown blendshape.
    The more-closed eye counts.
    - EAR below ear_fail, or blink at/above blink_fail: closed -> fail.
    - EAR below ear_low (narrowed) AND (blink >= blink_mid OR look-down >= look_down_max):
      half-closed / lids lowered -> fail. (eyes_half had blink only 0.23/0.37, but a low EAR
      plus a raised blink/look-down signal catches it.)
    - Only one weak signal: warn.
    """
    bs = face.blendshapes
    ear = min(eye_aspect_ratio(face, EYE_RIGHT), eye_aspect_ratio(face, EYE_LEFT))
    blink = max(bs.get("eyeBlinkLeft", 0.0), bs.get("eyeBlinkRight", 0.0))
    down = (bs.get("eyeLookDownLeft", 0.0) + bs.get("eyeLookDownRight", 0.0)) / 2
    narrowed = ear < t["ear_low"]
    if ear < t["ear_fail"] or blink >= t["blink_fail"]:
        level: Level = "fail"
    elif narrowed and (blink >= t["blink_mid"] or down >= t["look_down_max"]):
        level = "fail"
    elif narrowed or blink >= t["blink_mid"] or down >= t["look_down_max"]:
        level = "warn"
    else:
        level = "pass"
    msg = "" if level == "pass" else "Keep both eyes fully open and look straight at the camera."
    return Check("eyes_open", _soften(level, relaxed),
                 {"ear": _r(ear), "blink": _r(blink), "look_down": _r(down)},
                 {k: t[k] for k in ("ear_fail", "ear_low", "blink_fail", "blink_mid", "look_down_max")}, msg)


def gaze_offset(face) -> float:
    """Mean horizontal iris offset from the eye centre, as a share of eye width.
    0 = centred; + = iris towards the image right. Both eyes move the same way when looking
    sideways, so they are averaged."""
    offs = []
    for eye, iris in ((EYE_RIGHT, IRIS_RIGHT), (EYE_LEFT, IRIS_LEFT)):
        a, b = _pts(face, eye["corners"])           # image-left corner, image-right corner
        p = np.array(face.landmarks[iris][:2], float)
        ab = b - a
        frac = float(np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-6))  # 0 at a, 1 at b
        offs.append(frac - 0.5)
    return float(np.mean(offs))


def check_gaze(face, t: dict, relaxed: bool = False) -> Check:
    off = gaze_offset(face)
    a = abs(off)
    level: Level = "fail" if a > t["gaze_fail"] else "warn" if a > t["gaze_warn"] else "pass"
    msg = "" if level == "pass" else "Look straight at the camera lens."
    return Check("gaze", _soften(level, relaxed), _r(off), [t["gaze_warn"], t["gaze_fail"]], msg)


def check_expression(face, expression, t: dict, relaxed: bool = False) -> Check:
    """Neutral face: smile (mouthSmile blendshapes) and open mouth (inner-lip gap, scaled by
    the eye-to-chin distance so the photo size does not matter)."""
    bs = face.blendshapes
    smile = (bs.get("mouthSmileLeft", 0.0) + bs.get("mouthSmileRight", 0.0)) / 2
    kp = face.key_points
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2
    d = max(np.hypot(kp.chin.x - (kp.left_eye.x + kp.right_eye.x) / 2, kp.chin.y - eye_y), 1e-6)
    gap = float(np.linalg.norm(np.subtract(face.landmarks[UPPER_LIP_INNER][:2], face.landmarks[LOWER_LIP_INNER][:2])) / d)
    problems: list[tuple[Level, str]] = []
    if not expression.smile_allowed:
        lv: Level = "fail" if smile >= t["smile_fail"] else "warn" if smile >= t["smile_warn"] else "pass"
        problems.append((lv, "Keep a neutral face — no smile."))
    if expression.mouth_closed or not expression.teeth_visible:
        lv = "fail" if gap >= t["mouth_gap_fail"] else "warn" if gap >= t["mouth_gap_warn"] else "pass"
        problems.append((lv, "Close your mouth and relax your face."))
    level = _worst("pass", *(lv for lv, _ in problems))
    msg = " ".join(m for lv, m in problems if lv == level and lv != "pass")
    return Check("expression", _soften(level, relaxed), {"smile": _r(smile), "mouth_gap": _r(gap)},
                 {"smile": [t["smile_warn"], t["smile_fail"]], "mouth_gap": [t["mouth_gap_warn"], t["mouth_gap_fail"]]},
                 msg)


def sharpness_value(image: np.ndarray, face) -> float:
    """Laplacian variance of the face box, resized to a fixed width first so that a large
    photo and a small one of the same sharpness score the same.

    Contrast-normalised: the crop's brightness is scaled to a fixed standard deviation
    (SHARPNESS_NORM_STD) before the Laplacian. Laplacian variance grows with the SQUARE of
    the contrast, so a dark or flat photo scored as "blurry" without being blurred (eval
    classroom__dark: 9 -> 63 after normalising). The mean does not matter: the Laplacian
    of a constant is 0. A floor on the std (SHARPNESS_MIN_STD) stops a nearly uniform crop's
    noise being blown up into fake detail."""
    b = face.box
    h, w = image.shape[:2]
    x0, y0 = max(0, int(b.x)), max(0, int(b.y))
    x1, y1 = min(w, int(b.x + b.width)), min(h, int(b.y + b.height))
    crop = luma(np.ascontiguousarray(image[y0:y1, x0:x1]))
    if crop.size == 0:
        return 0.0
    tw = config.SHARPNESS_FACE_WIDTH_PX
    th = max(1, round(crop.shape[0] * tw / crop.shape[1]))
    crop = cv2.resize(crop, (tw, th), interpolation=cv2.INTER_AREA).astype(np.float64)
    crop *= config.SHARPNESS_NORM_STD / max(float(crop.std()), config.SHARPNESS_MIN_STD)
    return float(cv2.Laplacian(crop, cv2.CV_64F).var())


def check_sharpness(image: np.ndarray, face, t: dict) -> Check:
    v = sharpness_value(image, face)
    level: Level = "fail" if v < t["sharpness_fail"] else "warn" if v < t["sharpness_warn"] else "pass"
    msg = "" if level == "pass" else "The photo is blurry — hold the camera steady and make sure your face is in focus."
    return Check("sharpness", level, _r(v, 1), [t["sharpness_fail"], t["sharpness_warn"]], msg)


def check_exposure(image: np.ndarray, face, t: dict) -> Check:
    mask = face_hull_mask(image.shape, face).astype(bool)
    y = luma(image)[mask]
    mean = float(y.mean()) if y.size else 0.0
    clipped = float((y >= config.CLIP_LUMA).mean()) if y.size else 0.0
    problems: list[tuple[Level, str]] = []
    if mean < t["face_luma_min"]:
        problems.append(("fail", "Your face is too dark — find brighter, even light."))
    elif mean > t["face_luma_max"]:
        problems.append(("fail", "Your face is too bright — move away from strong light."))
    if clipped >= t["clipped_fail"] or clipped >= t["clipped_warn"]:
        lv: Level = "fail" if clipped >= t["clipped_fail"] else "warn"
        problems.append((lv, "Part of your face is washed out — avoid direct light or flash glare."))
    level = _worst("pass", *(lv for lv, _ in problems))
    msg = " ".join(m for lv, m in problems if lv == level and lv != "pass")
    return Check("exposure", level, {"face_luma": _r(mean, 1), "clipped": _r(clipped)},
                 {"face_luma": [t["face_luma_min"], t["face_luma_max"]],
                  "clipped": [t["clipped_warn"], t["clipped_fail"]]}, msg)


def light_ratio(image: np.ndarray, face) -> float:
    """Median face brightness of the darker half / the brighter half (1 = even).
    The face is split along its own vertical axis (through the nose tip, perpendicular to
    the eye line), so a tilted head is split correctly."""
    from engine.head import face_axes

    mask = face_hull_mask(image.shape, face).astype(bool)
    _, up, _ = face_axes(face)
    across = np.array([-up[1], up[0]])               # perpendicular to up: along the eye line
    nose = np.array([face.key_points.nose_tip.x, face.key_points.nose_tip.y])
    ys, xs = np.nonzero(mask)
    side = (xs - nose[0]) * across[0] + (ys - nose[1]) * across[1]
    y = luma(image)[ys, xs].astype(np.float32)
    left, right = y[side < 0], y[side >= 0]
    if left.size == 0 or right.size == 0:
        return 0.0
    a, b = float(np.median(left)), float(np.median(right))
    return min(a, b) / max(a, b, 1e-6)


def check_lighting(image: np.ndarray, face, t: dict) -> Check:
    r = light_ratio(image, face)
    level: Level = "fail" if r < t["light_ratio_fail"] else "warn" if r < t["light_ratio_warn"] else "pass"
    msg = "" if level == "pass" else "One side of your face is in shadow — face the light so it falls evenly."
    return Check("lighting", level, _r(r), [t["light_ratio_fail"], t["light_ratio_warn"]], msg)


def check_resolution(upscale: float, t: dict) -> Check:
    """upscale = output px per source px for the most-enlarged output. Enlarging invents
    detail, so a big factor means a soft print."""
    level: Level = "fail" if upscale > t["upscale_fail"] else "warn" if upscale > t["upscale_warn"] else "pass"
    msg = "" if level == "pass" else "Your photo is too low-resolution — move closer to the camera or use a better camera."
    return Check("resolution", level, _r(upscale, 2), [t["upscale_warn"], t["upscale_fail"]], msg)


def check_framing_side(face, image_width: int, t: dict) -> Check:
    """The face must not touch or nearly touch the left/right photo edge (a cut-off cheek or
    ear cannot be fixed). Gap measured in face widths."""
    b = face.box
    xs = [p[0] for p in face.landmarks]
    gap_px = min(min(xs), image_width - max(xs))     # may be < 0: landmarks outside the photo
    gap = gap_px / max(b.width, 1e-6)
    ok = gap >= t["side_margin_min"]
    return Check.from_bool("framing_side", ok, _r(gap), t["side_margin_min"],
                           "" if ok else "Move to the centre so your whole head is in the photo.")


def check_head_touches_side(touch: dict[str, float], face_gap: float | None, t: dict) -> Check:
    """Face or hair reaching the left/right edge of the finished photo, worst over the outputs.

    touch:    pipeline head_side_touch: share of head rows where the person mask (hair, ears,
              head covering) reaches each side.
    face_gap: pipeline face_side_gap: gap between the face landmarks (forehead, cheeks, chin:
              no hair, no ears) and the nearest side of the output, in face widths. None if
              it could not be measured.
    The crop sizes the head by its height, so a wide hairstyle, a bun or a turned head can
    still run off the side.
    - The FACE outline (plus head_side_face_margin_min) touches the side -> fail: part of the
      face itself is cut off.
    - Only the hair touches (over head_side_touch_max of the rows) -> warn: the photo is still
      usable, but looks cleaner with the hair tied back.
    """
    side = max(touch, key=touch.get)
    hair_over = touch[side] > t["head_side_touch_max"]
    face_touches = face_gap is not None and face_gap < t["head_side_face_margin_min"]
    if face_touches:
        level: Level = "fail"
        msg = "Your face reaches the side of the photo — face the camera and move to the centre."
    elif hair_over:
        level = "warn"
        msg = "Some of your hair is cut off at the side — tie it back for a cleaner photo."
    else:
        level, msg = "pass", ""
    value = {**{k: _r(v) for k, v in touch.items()}, "face_gap": None if face_gap is None else _r(face_gap)}
    threshold = {"hair_share_max": t["head_side_touch_max"], "face_margin_min": t["head_side_face_margin_min"]}
    return Check("head_touches_side", level, value, threshold, msg)


def check_framing_top(head) -> Check:
    """The top of the head (hair, or head covering) must be inside the photo. If the person
    mask reaches the top row, we cannot know where the head ends."""
    cut = bool(head.cut_off)
    return Check.from_bool("framing_top", not cut, head.hair_top_y, ">0",
                           "Move back so there is space above your head." if cut else "")


def check_framing_head_size(measured: dict, height_pct, relaxed: bool = False) -> Check:
    """Head height as % of the output, measured again on the finished photo (verify)."""
    pct = measured["head_pct"]
    lo, hi = height_pct
    level: Level = "pass" if lo <= pct <= hi else "fail"
    msg = "" if level == "pass" else ("Move back a little from the camera." if pct > hi else "Move a little closer to the camera.")
    return Check("framing_head_size", _soften(level, relaxed), _r(pct, 2), [lo, hi], msg)


def check_framing_eye_line(measured: dict, eye_line_pct, relaxed: bool = False) -> Check:
    """Eye line height above the bottom edge, % of the output height (only for rules that
    give one)."""
    h = measured["height"]
    pct = (h - measured["eye_y"]) / h * 100
    lo, hi = eye_line_pct
    level: Level = "pass" if lo <= pct <= hi else "fail"
    msg = "" if level == "pass" else "Keep the camera at eye level and your head straight."
    return Check("framing_eye_line", _soften(level, relaxed), _r(pct, 2), [lo, hi], msg)


def classify_colour(lab: tuple[float, float, float]) -> list[str]:
    """Every colour family (config.BG_COLOUR_FAMILIES) a CIELAB colour falls in."""
    L, a, b = lab
    chroma = float(np.hypot(a, b))
    out = []
    for name, f in config.BG_COLOUR_FAMILIES.items():
        if (L >= f.get("L_min", 0) and L <= f.get("L_max", 100) and chroma <= f.get("chroma_max", 999)
                and b >= f.get("b_min", -999) and b <= f.get("b_max", 999)):
            out.append(name)
    return out


# Why the background check failed (documents where edits are NOT allowed): one sentence each.
BACKGROUND_PROBLEMS = {
    "too_little": "We can hardly see the wall behind you: step back from the camera.",
    "texture": "There are objects, a pattern or edges behind you.",
    "uneven": "The wall behind you has a shadow or uneven light.",
    "colour": "The wall behind you is not the right colour.",
}


def wall_wanted(accepted: list[str]) -> str:
    if set(accepted) <= {"white", "off_white"}:
        return "a plain white wall"
    return "a plain light-coloured wall (white, cream or light grey)"


def background_message(accepted: list[str], problems: list[str] | None = None) -> str:
    """Retake message for a document whose rules do not allow edits: we may only crop and
    resize, so the customer must know the wall cannot be fixed afterwards, what is wrong with
    it, and what to stand in front of."""
    found = " ".join(BACKGROUND_PROBLEMS[p] for p in (problems or []) if p in BACKGROUND_PROBLEMS)
    return (f"For this document we can't change or remove the background: the rules only allow "
            f"cropping. {found + ' ' if found else ''}"
            f"Please retake in front of {wall_wanted(accepted)}, evenly lit, with nothing else behind you.")


def background_notice(edits_allowed: bool, has_target: bool, accepted: list[str]) -> str | None:
    """Shown BEFORE the photo (API: GET /api/documents/{slug}): None when we replace the
    background, otherwise what the customer must stand in front of."""
    if edits_allowed and has_target:
        return None
    return (f"The background can't be changed for this document: take the photo in front of "
            f"{wall_wanted(accepted)}, evenly lit, with nothing else behind you.")


def check_background(image: np.ndarray, alpha: np.ndarray, box: tuple[int, int, int, int],
                     accepted: list[str], t: dict, bottom_y: float | None = None) -> Check:
    """Edits NOT allowed: the real background stays, so it must already be right.

    Looks only inside `box` (source px: the area the output is cut from, or the area around
    the person when the crop was refused), above `bottom_y` (the chin), at pixels that are
    clearly background (alpha < BG_ALPHA_MAX) and a little away from the person.
    Why only above the chin: lower down the sides are mostly shoulders, and a shoulder the
    mask missed (eval perfect.jpg: a light shirt on white, alpha 0) was counted as dark,
    uneven "background". Beside and above the head is what the office sees. Three tests:
    - plain:  mean |luma - local average| (objects, patterns, edges) <= bg_texture_max
    - even:   p95 - p5 of heavily smoothed luma (shadow, light fall-off) <= bg_range_max
    - colour: the median colour is in one of the document's accepted families.
    Analysed at BG_ANALYSIS_MAX_SIDE px: the measures are about large areas, not pixels.
    """
    h, w = image.shape[:2]
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3])
    if bottom_y is not None:
        y1 = max(y0 + 1, min(y1, int(round(bottom_y))))
    region = [int(x0), int(y0), int(x1), int(y1)]
    img = image[y0:y1, x0:x1]
    al = alpha[y0:y1, x0:x1]
    s = config.BG_ANALYSIS_MAX_SIDE / max(img.shape[:2])
    if s < 1:
        size = (max(1, round(img.shape[1] * s)), max(1, round(img.shape[0] * s)))
        img = cv2.resize(img, size, interpolation=cv2.INTER_AREA)
        al = cv2.resize(al.astype(np.float32), size, interpolation=cv2.INTER_LINEAR)
    sw = img.shape[1]
    bg = (al < config.BG_ALPHA_MAX).astype(np.uint8)
    k = max(1, int(round(config.BG_ERODE_FRAC * sw)))
    bg = cv2.erode(bg, np.ones((2 * k + 1, 2 * k + 1), np.uint8)).astype(bool)
    frac = float(bg.mean())
    threshold = {"texture_max": t["bg_texture_max"], "range_max": t["bg_range_max"], "accepted": accepted}
    if frac < t["bg_min_frac"]:
        # Hardly any background visible (the person fills the frame): cannot judge it.
        return Check("background", "fail", {"background_frac": _r(frac), "region": region}, threshold,
                     background_message(accepted, ["too_little"]))

    y = luma(img).astype(np.float32)
    # Average luma of background pixels only around each pixel (normalised blur), so the
    # person's dark hair next to a white wall does not count as "texture".
    def bg_blur(sigma: float) -> np.ndarray:
        m = bg.astype(np.float32)
        num = cv2.GaussianBlur(y * m, (0, 0), sigma)
        den = cv2.GaussianBlur(m, (0, 0), sigma)
        return num / np.maximum(den, 1e-6)

    texture = float(np.abs(y - bg_blur(config.BG_TEXTURE_SIGMA_FRAC * sw))[bg].mean())
    smooth = bg_blur(config.BG_SMOOTH_SIGMA_FRAC * sw)[bg]
    spread = float(np.percentile(smooth, 95) - np.percentile(smooth, 5))
    lab = to_lab(img)[bg]
    median = tuple(float(v) for v in np.median(lab, axis=0))
    families = classify_colour(median)
    colour_ok = any(f in accepted for f in families)
    problems = [p for p, bad in (("texture", texture > t["bg_texture_max"]),
                                 ("uneven", spread > t["bg_range_max"]), ("colour", not colour_ok)) if bad]
    level: Level = "fail" if problems else "pass"
    value = {"texture": _r(texture, 2), "range": _r(spread, 1),
             "lab": [_r(v, 1) for v in median], "families": families, "background_frac": _r(frac),
             "region": region}
    return Check("background", level, value, threshold, background_message(accepted, problems) if problems else "")


def colour_name(hex_colour: str) -> str:
    """'white' / 'light grey' / 'background' for the contrast message."""
    from engine.background import parse_hex

    fams = classify_colour(tuple(to_lab(np.array([[parse_hex(hex_colour)]], np.uint8))[0, 0]))
    if "white" in fams:
        return "white"
    if "light_grey" in fams:
        return "light grey"
    return "new"


def check_contrast(image: np.ndarray, alpha: np.ndarray, face, target_hex: str, t: dict) -> Check:
    """Background replaced: warn when the hair or the clothes at the person's outline are
    close in colour to the new background (e.g. a white top on white), because the outline
    then disappears. Warn only, never fail: it is the customer's choice, and a white hijab
    must not fail a photo (CLAUDE.md rule 6).

    Ring = person pixels within CONTRAST_RING_FRAC face widths of the outline, minus the face
    itself. Hair = ring above the eyes, clothes = ring below the chin.
    """
    from engine.background import parse_hex

    fw = max(face.box.width, 1.0)
    fg = (alpha > 0.9).astype(np.uint8)
    dist = cv2.distanceTransform(fg, cv2.DIST_L2, 5)
    ring = (fg > 0) & (dist <= config.CONTRAST_RING_FRAC * fw)
    ring &= ~face_hull_mask(image.shape, face).astype(bool)
    kp = face.key_points
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2
    rows = np.arange(image.shape[0])[:, None]
    target = to_lab(np.array([[parse_hex(target_hex)]], np.uint8))[0, 0]
    shares: dict[str, float] = {}
    for name, region in (("hair", ring & (rows < eye_y)), ("clothes", ring & (rows > kp.chin.y))):
        ys, xs = np.nonzero(region)
        if ys.size == 0:
            shares[name] = 0.0
            continue
        lab = to_lab(image[ys, xs][None])[0]
        de = np.linalg.norm(lab - target, axis=1)        # CIE76 colour difference
        shares[name] = float((de < t["contrast_de_min"]).mean())
    worst = max(shares, key=shares.get)
    level: Level = "warn" if shares[worst] >= t["contrast_share_warn"] else "pass"
    colour = colour_name(target_hex)
    msg = ""
    if level == "warn":
        msg = (f"Wear darker or coloured clothing — your top blends into the {colour} background."
               if worst == "clothes" else
               f"Your hair or head covering is close to the {colour} background colour — its edge may not show clearly.")
    return Check("contrast", level, {k: _r(v) for k, v in shares.items()},
                 {"delta_e_min": t["contrast_de_min"], "share_warn": t["contrast_share_warn"]}, msg)


def check_mask_quality(uncertain_edge_frac: float, t: dict) -> Check:
    level: Level = "warn" if uncertain_edge_frac >= t["uncertain_edge_warn"] else "pass"
    msg = "" if level == "pass" else "Some edges (like hair) were hard to separate from the background — a plain wall behind you gives a cleaner result."
    return Check("mask_quality", level, _r(uncertain_edge_frac), t["uncertain_edge_warn"], msg)


# ------------------------------------------------------------------ all checks


def run_checks(analysis, document, *, upscale: float | None = None, measured: dict | None = None,
               crop_box: tuple[int, int, int, int] | None = None, age_group: str | None = None,
               side_touch: dict[str, float] | None = None, face_side_gap: float | None = None) -> list[Check]:
    """Every quality check for one photo (pipeline.Analysis) and one document.

    upscale:  largest output px per source px over the cropped outputs, refused crops
              included (the scale they would have used); None when no crop was planned.
    measured: the verify step's numbers for the first cropped output (head_pct, eye_y,
              height), or None when no cropped output was made.
    crop_box: source-pixel box the first cropped output is cut from (for the background
              check); falls back to the background model's crop box.
    side_touch: worst {"left", "right"} head_side_touch over the cropped outputs (verify),
              or None when no cropped output was made.
    face_side_gap: smallest gap between the face landmarks and an output side, in face
              widths, over the cropped outputs (verify), or None.
    """
    t = config.quality_for(document.quality_overrides)
    rel = relaxations(document, age_group)
    fm = analysis.face
    checks = [check_one_face(fm.face_count)]
    face = fm.face
    if face is None:
        return checks
    image = analysis.image
    checks += [
        check_pose(face.pose, document.edits_allowed, t, "pose_relaxed" in rel),
        check_eyes_open(face, t, "eyes_open_relaxed" in rel),
        check_gaze(face, t, "gaze_relaxed" in rel),
        check_expression(face, document.expression, t, "expression_relaxed" in rel),
        check_sharpness(image, face, t),
        check_exposure(image, face, t),
        check_lighting(image, face, t),
    ]
    if upscale is not None:
        checks.append(check_resolution(upscale, t))
    checks.append(check_framing_side(face, fm.image_width, t))
    if side_touch is not None:
        checks.append(check_head_touches_side(side_touch, face_side_gap, t))
    if analysis.head is not None:
        checks.append(check_framing_top(analysis.head))
    if measured and "head_pct" in measured:
        checks.append(check_framing_head_size(measured, document.head.height_pct, "head_size_relaxed" in rel))
        if document.head.eye_line_pct is not None:
            checks.append(check_framing_eye_line(measured, document.head.eye_line_pct, "eye_position_relaxed" in rel))
    if analysis.bg is not None:
        replaced = document.edits_allowed and document.background.target is not None
        if replaced:
            checks.append(check_contrast(image, analysis.bg.alpha, face, document.background.target, t))
        elif not document.edits_allowed:
            # The output's crop box; if the crop was refused (no box), the head-and-shoulders
            # area the background model ran on: the source photo around the person.
            b = analysis.bg.crop_box
            box = crop_box or (int(b.x), int(b.y), int(b.x + b.width), int(b.y + b.height))
            checks.append(check_background(image, analysis.bg.alpha, box, document.background.accepted, t,
                                            bottom_y=face.key_points.chin.y))
        checks.append(check_mask_quality(analysis.bg.flags.uncertain_edge_frac, t))
    return checks
