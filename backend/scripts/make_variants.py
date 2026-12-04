r"""Synthetic test photos with KNOWN expected results, for the accuracy report.

From backend\:
    python scripts\make_variants.py

Takes eval\photos\perfect.jpg and classroom.jpg and writes eval\variants\<base>__<variant>.jpg
plus eval\variants\labels.csv (same columns as eval\labels.csv). eval\variants is gitignored
(the variants are real faces).

How the labels are made: each variant's label = its base photo's label (eval\labels.csv)
PLUS the checks that the defect we add must break (VARIANTS below), and the checks it is
expected only to WARN on (the *_warned columns). The labels come from
what we did to the photo, never from running the checks, so the report can catch the checks
being wrong. The engine is used only for geometry: the face box (where to centre the blur,
the light ramp, the rotation) and the person mask (to swap in a busy background).

Deterministic: fixed random seed, so the same photos give the same variants.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))  # so `engine` imports work when run as a script

from engine.face import measure_face  # noqa: E402
from engine.image_io import load_image  # noqa: E402
from engine.pipeline import analyse  # noqa: E402

PHOTOS = BACKEND / "eval" / "photos"
OUT = BACKEND / "eval" / "variants"
LABELS = BACKEND / "eval" / "labels.csv"
BASES = ("perfect.jpg", "classroom.jpg")
SEED = 6

# variant name -> (checks it must FAIL for edits documents, ... for no_edits documents,
#                  checks it must only WARN on (both groups), note). Why each one, in short:
VARIANTS: dict[str, tuple[list[str], list[str], list[str], str]] = {
    # The whole photo darker: the face too dark; the wall turns grey (no longer white/light).
    "dark": (["exposure"], ["exposure", "background"], [], "brightness x0.55"),
    "overexposed": (["exposure"], ["exposure"], [], "brightness x2.6, clipped"),
    "blurred": (["sharpness"], ["sharpness"], [], "Gaussian blur, sigma 3% of face width"),
    # Edits allowed: we straighten up to roll_max_straighten_deg, so 8 deg is fixed and 15 deg
    # (about 16-17 deg in total with the photo's own tilt) is only a warning. No edits: any
    # visible tilt fails.
    "rot8": ([], ["pose"], [], "rotated 8 deg (adds to the existing tilt)"),
    "rot15": ([], ["pose"], [], "rotated 15 deg (adds to the existing tilt); edits: pose warn only"),
    "lowres": (["resolution"], ["resolution"], [], "downscaled x0.25"),
    # Light ramp across the face; it also falls across the wall, which becomes uneven.
    # Lighting is expected to WARN, not fail: the fail threshold stays lenient because a
    # stricter one would sit too close to real photos in ordinary room light (DECISIONS, 6b).
    "sidelit": ([], ["background"], ["lighting"], "light ramp 1.0 -> 0.35 across the face"),
    # Edits allowed: the background is replaced, so a busy one does not matter.
    "busybg": ([], ["background"], [], "background swapped for a busy texture"),
}


# ------------------------------------------------------------------ the defects


def _face(img: np.ndarray):
    f = measure_face(img).face
    if f is None:
        raise SystemExit("no face found in a base photo")
    return f


def scale_brightness(img: np.ndarray, gain: float) -> np.ndarray:
    return np.clip(img.astype(np.float32) * gain, 0, 255).astype(np.uint8)


def blur(img: np.ndarray, face) -> np.ndarray:
    # Sigma relative to the face, so a big and a small photo get the same visible blur.
    return cv2.GaussianBlur(img, (0, 0), 0.03 * face.box.width)


def rotate(img: np.ndarray, face, degrees: float) -> np.ndarray:
    """Rotate about the eye midpoint, in the direction that ADDS to the photo's own tilt (so
    "15 deg" really means at least 15 deg of tilt). Edges are filled by replicating the
    border pixels, so no black corners appear (they would look like a dark background)."""
    kp = face.key_points
    centre = ((kp.left_eye.x + kp.right_eye.x) / 2, (kp.left_eye.y + kp.right_eye.y) / 2)
    h, w = img.shape[:2]

    def turned(angle: float) -> np.ndarray:
        m = cv2.getRotationMatrix2D(centre, angle, 1.0)
        return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    # The sign convention of roll vs OpenCV's angle is easy to get wrong, so try one way and
    # keep it only if the measured tilt grew; otherwise turn the other way.
    out = turned(degrees)
    after = measure_face(out).face
    if after is None or abs(after.pose.roll) < abs(face.pose.roll) + degrees / 2:
        out = turned(-degrees)
    return out


def downscale(img: np.ndarray, factor: float) -> np.ndarray:
    h, w = img.shape[:2]
    return cv2.resize(img, (round(w * factor), round(h * factor)), interpolation=cv2.INTER_AREA)


def side_light(img: np.ndarray, face) -> np.ndarray:
    """Multiply by a horizontal ramp across the face box: 0.35 on one edge, 1.0 on the
    other, flat beyond. Like a lamp on one side.
    The ramp darkens the side that is ALREADY darker (mean brightness of each half of the
    face box): darkening the brighter side could even the light out instead (classroom.jpg
    is darker on the image right)."""
    b = face.box
    x0, x1 = int(max(b.x, 0)), int(min(b.x + b.width, img.shape[1]))
    y0, y1 = int(max(b.y, 0)), int(min(b.y + b.height, img.shape[0]))
    mid = (x0 + x1) // 2
    face_luma = img[y0:y1].mean(axis=2)
    left_darker = face_luma[:, x0:mid].mean() <= face_luma[:, mid:x1].mean()
    x = np.arange(img.shape[1], dtype=np.float32)
    ends = [0.35, 1.0] if left_darker else [1.0, 0.35]
    ramp = np.interp(x, [b.x, b.x + b.width], ends).astype(np.float32)
    return np.clip(img.astype(np.float32) * ramp[None, :, None], 0, 255).astype(np.uint8)


def busy_texture(h: int, w: int, rng: np.random.Generator) -> np.ndarray:
    """Random coloured rectangles over stripes: about as un-plain as a background gets."""
    tex = np.zeros((h, w, 3), np.uint8)
    stripe = max(4, w // 60)
    for x0 in range(0, w, stripe * 2):
        tex[:, x0:x0 + stripe] = rng.integers(0, 256, 3)
    for _ in range(400):
        x0, y0 = int(rng.integers(0, w)), int(rng.integers(0, h))
        x1, y1 = x0 + int(rng.integers(w // 40, w // 6)), y0 + int(rng.integers(h // 40, h // 6))
        cv2.rectangle(tex, (x0, y0), (x1, y1), [int(v) for v in rng.integers(0, 256, 3)], -1)
    return tex


def swap_background(img: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Person (the engine's background-removal mask) over a busy texture."""
    a = analyse(img)
    alpha = a.bg.alpha[..., None].astype(np.float32)        # 0-1, full image size
    tex = busy_texture(img.shape[0], img.shape[1], rng).astype(np.float32)
    return np.clip(img * alpha + tex * (1 - alpha), 0, 255).astype(np.uint8)


def make(name: str, img: np.ndarray, face, rng: np.random.Generator) -> np.ndarray:
    if name == "dark":
        return scale_brightness(img, 0.55)
    if name == "overexposed":
        return scale_brightness(img, 2.6)
    if name == "blurred":
        return blur(img, face)
    if name == "rot8":
        return rotate(img, face, 8)
    if name == "rot15":
        return rotate(img, face, 15)
    if name == "lowres":
        return downscale(img, 0.25)
    if name == "sidelit":
        return side_light(img, face)
    if name == "busybg":
        return swap_background(img, rng)
    raise ValueError(name)


# ------------------------------------------------------------------ labels


def read_labels(path: Path) -> dict[str, dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return {row["photo"]: row for row in csv.DictReader(f)}


def combine(base: str, added: list[str]) -> str:
    """Base photo's failed ids plus the variant's, each once, in a stable order."""
    ids = base.split() + [i for i in added if i not in base.split()]
    return " ".join(ids)


def variant_label(base_row: dict, name: str) -> dict:
    add_edits, add_no_edits, add_warned, note = VARIANTS[name]
    stem = Path(base_row["photo"]).stem
    edits = combine(base_row["edits_failed"], add_edits)
    no_edits = combine(base_row["no_edits_failed"], add_no_edits)
    return {"photo": f"{stem}__{name}.jpg",
            "edits_verdict": "fail" if edits else "pass", "edits_failed": edits,
            "no_edits_verdict": "fail" if no_edits else "pass", "no_edits_failed": no_edits,
            "edits_warned": combine(base_row.get("edits_warned", ""), add_warned),
            "no_edits_warned": combine(base_row.get("no_edits_warned", ""), add_warned),
            "note": f"{note} (from {base_row['photo']})"}


def main() -> int:
    labels = read_labels(LABELS)
    OUT.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    rows = []
    for base in BASES:
        img = load_image(PHOTOS / base)
        face = _face(img)
        for name in VARIANTS:
            row = variant_label(labels[base], name)
            out = make(name, img, face, rng)
            Image.fromarray(out).save(OUT / row["photo"], quality=95)
            rows.append(row)
            print(f"wrote {row['photo']}")
    with (OUT / "labels.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"saved {len(rows)} variants and labels.csv to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
