r"""Debug images for background-replacement edges: mask, uncertain band, halos, holes, zoomed
hair-top and shoulder crops, per photo and per model.

From backend\ (PowerShell):
    python scripts\edge_debug.py --export-upload in-passport     (once: copies the latest upload
                                                                   for that document from storage)
    python scripts\edge_debug.py [--models isnet-general-use birefnet-portrait-int8] [--tag after]
    python scripts\edge_debug.py --time birefnet-portrait --runs 3   (timing only)

Inputs: the photos named in EXAMPLES (eval\photos) plus every image in eval\edge_debug\inputs.
Output: eval\edge_debug\<tag>\ (gitignored: real faces); --out picks another eval\edge_debug
folder (the gallery's "before" run executes this script in a worktree of the old code and
writes into the main folder).
    <photo>__<model>__edges.png
                           rows = hair top, left shoulder, right shoulder; columns = original,
                           raw model alpha, cleaned alpha, uncertain band (magenta), result on the
                           target colour, result on the dark probe colour, problem map
                           (red = halo, orange = probe halo, yellow = hole, cyan = grey/old wall)
    <photo>__<model>__target.png / __probe.png / __alpha.npy   for scripts\quality_gallery.py
    scores.json            edge-quality numbers and zoom boxes per photo x model
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))  # so `engine` and `app` import when run as a script

from engine import config  # noqa: E402
from engine.background import (  # noqa: E402
    composite, estimate_foreground, get_bg_session, predict_alpha, release_bg_session, remove_background,
)
from engine.edge_quality import measure  # noqa: E402
from engine.face import measure_face, refine_face  # noqa: E402
from engine.image_io import load_image  # noqa: E402

EVAL = BACKEND / "eval"
OUT = EVAL / "edge_debug"
INPUTS = OUT / "inputs"
EXAMPLES = ["classroom.jpg", "tilted_smile.jpg", "perfect.jpg", "dark_blue.jpg"]
PANEL = 280  # px, width of each zoomed panel


def example_paths() -> list[Path]:
    photos = OUT.parent / "photos"   # eval\photos next to the output folder
    paths = [photos / n for n in EXAMPLES if (photos / n).exists()]
    if INPUTS.exists():
        paths += sorted(p for p in INPUTS.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    return paths


def target_for(path: Path) -> str:
    """The document colour the example is judged on: the uploads were made for a white
    document (in-passport); the eval photos use white too (ae, in, the most common target)."""
    return "#FFFFFF"


def export_upload(slug: str) -> Path:
    """Copy the newest original uploaded for document `slug` into eval\\edge_debug\\inputs."""
    from sqlalchemy import select

    from app.database import SessionLocal
    from app.models import DocumentRule, Order, Photo
    from app.storage import get_storage

    with SessionLocal() as s:
        photo = s.scalar(select(Photo).join(Order, Photo.order_id == Order.id)
                         .join(DocumentRule, Order.document_rule_id == DocumentRule.id)
                         .where(DocumentRule.slug == slug, Photo.kind == "original")
                         .order_by(Photo.created_at.desc()).limit(1))
        if photo is None:
            raise SystemExit(f"no uploaded original for {slug}")
        data = get_storage().open(photo.storage_key)
    INPUTS.mkdir(parents=True, exist_ok=True)
    dest = INPUTS / f"upload_{slug}.jpg"
    dest.write_bytes(data)
    print(f"exported {photo.storage_key} -> {dest}")
    return dest


def find_face(img):
    f = measure_face(img)
    if config.FACE_REFINE:
        f = refine_face(img, f)
    return f


def regions(face, alpha: np.ndarray) -> dict[str, tuple[int, int, int, int]]:
    """Zoom boxes (x0, y0, x1, y1) in full-image pixels: hair top, left and right shoulder."""
    h, w = alpha.shape
    b, kp = face.box, face.key_points
    fw = b.width
    cx = b.x + b.width / 2
    eye_y = (kp.left_eye.y + kp.right_eye.y) / 2
    chin_y = kp.chin.y
    cols = slice(max(0, int(cx - 0.4 * fw)), min(w, int(cx + 0.4 * fw)))
    fg_rows = np.flatnonzero((alpha[:, cols] > 0.5).mean(axis=1) > 0.15)
    top = int(fg_rows[0]) if fg_rows.size else int(b.y)

    def box(x, y, half_w, half_h):
        x0, y0 = int(max(0, x - half_w)), int(max(0, y - half_h))
        return x0, y0, int(min(w, x0 + 2 * half_w)), int(min(h, y0 + 2 * half_h))

    out = {"hair_top": box(cx, top + 0.1 * fw, 0.55 * fw, 0.3 * fw)}
    ys = int(min(h - 1, chin_y + 1.0 * (chin_y - eye_y)))
    row = np.flatnonzero(alpha[ys] > 0.5)
    if row.size:
        out["shoulder_left"] = box(row[0], ys, 0.3 * fw, 0.3 * fw)
        out["shoulder_right"] = box(row[-1], ys, 0.3 * fw, 0.3 * fw)
    return out


def panel(rgb: np.ndarray, label: str) -> np.ndarray:
    h, w = rgb.shape[:2]
    p = cv2.resize(rgb, (PANEL, max(1, round(h * PANEL / max(w, 1)))), interpolation=cv2.INTER_NEAREST)
    cv2.rectangle(p, (0, 0), (len(label) * 8 + 8, 18), (0, 0, 0), -1)
    cv2.putText(p, label, (4, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1, cv2.LINE_AA)
    return p


def grey3(a: np.ndarray) -> np.ndarray:
    return np.repeat((np.clip(a, 0, 1) * 255).astype(np.uint8)[..., None], 3, axis=2)


def run_one(path: Path, model: str, tag: str) -> dict:
    img = load_image(path)
    fm = find_face(img)
    if fm.face is None:
        return {"error": "no face"}
    face = fm.face
    h, w = img.shape[:2]
    t = time.perf_counter()
    bg = remove_background(img, fm, model)
    t_bg = time.perf_counter() - t
    t = time.perf_counter()
    try:
        fg = estimate_foreground(img, bg.alpha, bg.crop_box, face)
    except TypeError:   # the pre-fix engine (gallery "before" worktree) takes no face
        fg = estimate_foreground(img, bg.alpha, bg.crop_box)
    t_fg = time.perf_counter() - t
    # The raw model alpha again (cheap for the debug: same crop; only for the picture). For
    # birefnet this doubles the time, so it is skipped and the cleaned alpha shown instead.
    box = bg.crop_box
    ys, xs = slice(int(box.y), int(box.y + box.height)), slice(int(box.x), int(box.x + box.width))
    raw = np.zeros((h, w), np.float32)
    if model == "isnet-general-use":
        raw[ys, xs] = predict_alpha(img[ys, xs], model)[0]
    else:
        raw = bg.alpha
    target = target_for(path)
    out_t = composite(img, bg.alpha, fg, target)
    out_p = composite(img, bg.alpha, fg, config.EDGE_Q_PROBE_HEX)
    q, maps = measure(img, bg.alpha, fg, target, face, box)

    # Full-size maps from the crop-box maps.
    def full(m):
        f = np.zeros((h, w), bool)
        f[ys, xs] = m
        return f
    unc = img.copy()
    u = (bg.alpha > config.UNCERTAIN_LOW) & (bg.alpha < config.UNCERTAIN_HIGH)
    unc[u] = (0.4 * unc[u] + 0.6 * np.array([255, 0, 255])).astype(np.uint8)
    prob = out_t.copy()
    for m, col in ((maps.grey, (0, 220, 255)), (maps.hole, (255, 230, 0)),
                   (maps.probe_halo, (255, 140, 0)), (maps.halo, (255, 0, 0))):
        prob[full(m)] = col

    rows = []
    for name, (x0, y0, x1, y1) in regions(face, bg.alpha).items():
        sl = (slice(y0, y1), slice(x0, x1))
        rows.append(np.hstack([panel(img[sl], f"{name} original"), panel(grey3(raw[sl]), "raw alpha"),
                               panel(grey3(bg.alpha[sl]), "clean alpha"), panel(unc[sl], "uncertain"),
                               panel(out_t[sl], f"on {target}"), panel(out_p[sl], "on probe"),
                               panel(prob[sl], "problems")]))
    width = max(r.shape[1] for r in rows)
    sheet = np.vstack([np.pad(r, ((0, 4), (0, width - r.shape[1]), (0, 0)), constant_values=255) for r in rows])
    OUT.mkdir(parents=True, exist_ok=True)
    tdir = OUT / tag
    tdir.mkdir(parents=True, exist_ok=True)
    Image.fromarray(sheet).save(tdir / f"{path.stem}__{model}__edges.png")
    # For the gallery: the results, the mask, and the face points it needs to find the crops.
    Image.fromarray(out_t).save(tdir / f"{path.stem}__{model}__target.png")
    Image.fromarray(out_p).save(tdir / f"{path.stem}__{model}__probe.png")
    np.save(tdir / f"{path.stem}__{model}__alpha.npy", bg.alpha.astype(np.float16))
    return {**q.to_dict(), "regions": {k: list(map(int, v)) for k, v in regions(face, bg.alpha).items()},
            "background_s": round(t_bg, 1), "model_s": round(bg.timing_ms["model"] / 1000, 1),
            "foreground_s": round(t_fg, 2), "uncertain_edge_frac": round(bg.flags.uncertain_edge_frac, 3)}


def time_model(model: str, runs: int, paths: list[Path]) -> None:
    t = time.perf_counter()
    get_bg_session(model)
    print(f"{model}: load {time.perf_counter() - t:.1f} s (incl. pymatting warm-up)")
    img = load_image(paths[0])
    fm = find_face(img)
    for i in range(runs):
        bg = remove_background(img, fm, model)
        print(f"  run {i + 1} on {paths[0].name}: model {bg.timing_ms['model'] / 1000:.1f} s, "
              f"total background {sum(bg.timing_ms.values()) / 1000:.1f} s")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", default=["isnet-general-use"])
    ap.add_argument("--tag", default="after", help="sub-folder for this run: before / after")
    ap.add_argument("--out", type=Path, help="output folder (default eval\\edge_debug)")
    ap.add_argument("--export-upload", metavar="SLUG")
    ap.add_argument("--time", metavar="MODEL")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--only", nargs="+", help="photo stems to run (default: all examples)")
    args = ap.parse_args()
    global OUT, INPUTS
    if args.out:
        OUT, INPUTS = args.out, args.out / "inputs"
    if args.export_upload:
        export_upload(args.export_upload)
        return 0
    paths = example_paths()
    if args.only:
        paths = [p for p in paths if p.stem in args.only]
    if args.time:
        time_model(args.time, args.runs, paths)
        return 0
    scores_file = OUT / args.tag / "scores.json"
    scores = json.loads(scores_file.read_text(encoding="utf-8")) if scores_file.exists() else {}
    scores_file.parent.mkdir(parents=True, exist_ok=True)
    for model in args.models:
        for p in paths:
            r = run_one(p, model, args.tag)
            scores.setdefault(p.stem, {})[model] = r
            print(f"{p.stem:24} {model:18} {r}", flush=True)
            # Saved after every photo: a BiRefNet run takes minutes per photo, and a crash
            # (e.g. out of memory) must not lose the scores of the photos already done.
            scores_file.write_text(json.dumps(scores, indent=1), encoding="utf-8")
        release_bg_session(model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
