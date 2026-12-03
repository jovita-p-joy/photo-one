r"""Compare the background models on every photo in eval/photos.

Usage (from backend/, PowerShell):
    python scripts\bench_bg.py [--photos eval\photos] [--out eval\bench] [--color "#FFFFFF"]

Writes to the output folder (gitignored: it contains real faces):
- <photo>_compare.jpg  original | one result per model, each with its mask as a small inset
- bench.md, bench.csv  time per photo per model, plus the quality flags and head top

Models run one after another and each is released before the next is loaded, so only one
large model is in memory at a time.
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))  # so `engine` imports work when run as a script

from engine import config  # noqa: E402
from engine.background import (  # noqa: E402
    bg_model_available,
    composite,
    estimate_foreground,
    get_bg_session,
    release_bg_session,
    remove_background,
)
from engine.face import measure_face  # noqa: E402
from engine.head import measure_head_top  # noqa: E402
from engine.image_io import load_image  # noqa: E402

PHOTO_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
TILE_H = 600  # height of each panel in the comparison image


def ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def tile(rgb: np.ndarray, label: str, mask: np.ndarray | None = None) -> np.ndarray:
    """Resize to TILE_H high, add a label and (optionally) the mask as a corner inset."""
    h, w = rgb.shape[:2]
    t = cv2.resize(rgb, (round(w * TILE_H / h), TILE_H), interpolation=cv2.INTER_AREA)
    if mask is not None:
        mh = TILE_H // 4
        m = cv2.resize((mask * 255).astype(np.uint8), (round(mask.shape[1] * mh / mask.shape[0]), mh))
        t[-mh:, -m.shape[1]:] = np.repeat(m[..., None], 3, axis=2)
    cv2.rectangle(t, (0, 0), (len(label) * 11 + 12, 28), (0, 0, 0), -1)
    cv2.putText(t, label, (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
    return t


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--photos", type=Path, default=BACKEND / "eval" / "photos")
    parser.add_argument("--out", type=Path, default=BACKEND / "eval" / "bench")
    parser.add_argument("--color", default="#FFFFFF")
    parser.add_argument("--models", nargs="+", default=list(config.BG_MODELS))
    args = parser.parse_args()

    photos = sorted(p for p in args.photos.iterdir() if p.suffix.lower() in PHOTO_TYPES)
    if not photos:
        print(f"no photos in {args.photos}", file=sys.stderr)
        return 1
    models = [m for m in args.models if bg_model_available(m)]
    for m in set(args.models) - set(models):
        print(f"skipping {m}: model file missing (python scripts/download_models.py)", file=sys.stderr)
    args.out.mkdir(parents=True, exist_ok=True)

    # Load each photo and find its face once; the face step is the same for every model.
    images, faces, skipped = {}, {}, {}
    for p in photos:
        img = load_image(p)
        f = measure_face(img)
        if f.face is None:
            skipped[p.name] = f.reason
            continue
        images[p.name], faces[p.name] = img, f
        print(f"{p.name}: {img.shape[1]}x{img.shape[0]}, {f.face_count} face(s)")

    rows, panels, load_ms = [], {n: [tile(images[n], "original")] for n in images}, {}
    for model in models:
        t = time.perf_counter()
        get_bg_session(model)
        load_ms[model] = ms(t)
        print(f"\n{model}: loaded in {load_ms[model]} ms")
        for name, img in images.items():
            t0 = time.perf_counter()
            bg = remove_background(img, faces[name], model)
            t = time.perf_counter()
            fg = estimate_foreground(img, bg.alpha, bg.crop_box)
            fg_ms = ms(t)
            out = composite(img, bg.alpha, fg, args.color)
            head = measure_head_top(bg.alpha, faces[name].face)
            total = ms(t0)
            panels[name].append(tile(out, model, bg.alpha))
            f = bg.flags
            rows.append({
                "photo": name, "model": model, "total_ms": total,
                "model_ms": bg.timing_ms["model"], "cleanup_ms": bg.timing_ms["cleanup"],
                "foreground_ms": fg_ms,
                "uncertain_edge": round(f.uncertain_edge_frac, 3),
                "removed_blobs": round(f.removed_blob_frac, 3),
                "face_fg": round(f.face_fg_frac, 3),
                "touches_top": f.touches_top, "touches_crop_top": f.touches_crop_top,
                "head_source": head.source, "head_conf": round(head.confidence, 2),
            })
            print(f"  {name}: {total} ms (model {bg.timing_ms['model']} ms, foreground {fg_ms} ms)")
        release_bg_session(model)

    for name, tiles in panels.items():
        Image.fromarray(np.hstack(tiles)).save(args.out / f"{Path(name).stem}_compare.jpg", quality=90)

    with (args.out / "bench.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["photo"])
        w.writeheader()
        w.writerows(rows)

    md = ["# Background model benchmark", "",
          f"Background {args.color}. Model load time (once per process, incl. pymatting warm-up): "
          + ", ".join(f"{m} {v / 1000:.1f} s" for m, v in load_ms.items()), ""]
    if rows:
        cols = list(rows[0])
        md += ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        md += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]
        # pymatting's one-off load is part of "model load" (warm_up_foreground), so every
        # row is a normal per-photo time and all rows count.
        keys = ("total_ms", "model_ms", "cleanup_ms", "foreground_ms")
        md += ["", "## Mean time per photo", "", "| model | " + " | ".join(keys) + " |", "|---" * 5 + "|"]
        for m in models:
            rs = [r for r in rows if r["model"] == m]
            md.append(f"| {m} | " + " | ".join(f"{np.mean([r[k] for r in rs]):.0f}" for k in keys) + " |")
    if skipped:
        md += ["", "## Skipped (no face)", ""] + [f"- {n}: {why}" for n, why in skipped.items()]
    (args.out / "bench.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nwrote {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
