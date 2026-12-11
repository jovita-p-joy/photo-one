r"""Studio finish before / after, for scripts\quality_gallery.py (the "finish" columns).

From backend\ (PowerShell), AFTER edge_debug.py has saved its masks in eval\edge_debug\after\:
    python scripts\finish_debug.py                 (all photos, both models, in-passport + EU)
    python scripts\quality_gallery.py

No background model runs here: each photo's mask is the one edge_debug.py saved
(<photo>__<model>__alpha.npy). Face, edge colours and head top are measured again (a few
seconds), then the REAL pipeline (process_document) makes the document twice: with
config.FINISH_ENABLED off ("before") and on ("after"). So the columns show exactly what a
customer would get, sharpening after the resize included.

Output: eval\edge_debug\finish\ (gitignored: real faces)
    <photo>__<model>__<doc>__before.png / __after.png   the digital output
    finish.json   per photo x model x doc: the finish report, the verdict before / after,
                  and the face guides (eye, chin, head top) in output pixels for the zooms
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from engine import config  # noqa: E402
from engine.background import BackgroundFlags, BackgroundResult, estimate_foreground, head_crop_box  # noqa: E402
from engine.head import measure_head_top  # noqa: E402
from engine.image_io import load_image  # noqa: E402
from engine.pipeline import Analysis, documents_from_disk, process_document  # noqa: E402

from edge_debug import example_paths, find_face  # noqa: E402  (same folder; same photos)

AFTER = BACKEND / "eval" / "edge_debug" / "after"
OUT = BACKEND / "eval" / "edge_debug" / "finish"
MODELS = ["isnet-general-use", "birefnet-portrait-int8"]
DOCS = ["in-passport", "eu-schengen-visa"]   # white (#FFFFFF) and the one grey target (#EBEBEB)


def analysis_from_saved(path: Path, model: str, folder: Path = AFTER) -> Analysis | None:
    """An Analysis like pipeline.analyse() makes, with the saved mask instead of a model run."""
    mask = folder / f"{path.stem}__{model}__alpha.npy"
    if not mask.exists():
        return None
    img = load_image(path)
    fm = find_face(img)
    if fm.face is None:
        return None
    alpha = np.load(mask).astype(np.float32)
    h, w = alpha.shape
    box = head_crop_box(fm.face, w, h)   # where the model ran (same maths as remove_background)
    # Flags: only read by the quality checks, which the finish does not change. Neutral values.
    flags = BackgroundFlags(uncertain_edge_frac=0.0, removed_blob_frac=0.0, touches_top=False,
                            touches_crop_top=False, face_fg_frac=1.0, face_fully_foreground=True,
                            holes_filled_px=0)
    bg = BackgroundResult(alpha=alpha, crop_box=box, flags=flags, timing_ms={}, model=model)
    fg = estimate_foreground(img, alpha, box, fm.face)
    head = measure_head_top(alpha, fm.face)
    return Analysis(img, fm, bg, fg, head)


def digital(result) -> tuple[np.ndarray, dict] | None:
    """The first cropped digital output's pixels and its verify numbers."""
    for rendered, rep in zip(result.outputs, result.reports):
        if rep.kind == "digital" and rep.cropped:
            m = rep.measured
            return rendered.rgb, {k: round(float(m[k]), 1) for k in ("eye_x", "eye_y", "chin_y", "top_y") if k in m}
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", help="photo stems (default: all edge_debug examples)")
    ap.add_argument("--models", nargs="+", default=MODELS)
    args = ap.parse_args()
    docs = documents_from_disk()
    OUT.mkdir(parents=True, exist_ok=True)
    out_file = OUT / "finish.json"
    data = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {}
    paths = [p for p in example_paths() if not args.only or p.stem in args.only]
    for p in paths:
        for model in args.models:
            t = time.perf_counter()
            an = analysis_from_saved(p, model)
            if an is None:
                print(f"{p.stem:22} {model:24} skipped (no saved mask or no face)")
                continue
            for slug in DOCS:
                entry: dict = {}
                for label, on in (("before", False), ("after", True)):
                    config.FINISH_ENABLED = on
                    res = process_document(an, docs[slug])
                    d = digital(res)
                    entry[f"verdict_{label}"] = res.verdict
                    if d is None:
                        continue
                    rgb, guides = d
                    Image.fromarray(rgb).save(OUT / f"{p.stem}__{model}__{slug}__{label}.png")
                    entry["guides"] = guides
                    if on:
                        entry["finish"] = res.finish
                config.FINISH_ENABLED = True
                data.setdefault(p.stem, {}).setdefault(model, {})[slug] = entry
                f = entry.get("finish") or {}
                print(f"{p.stem:22} {model:24} {slug:18} {entry['verdict_before']}->{entry['verdict_after']} "
                      f"wb={f.get('wb_used')} {f.get('wb_gains')} exp={f.get('exposure_gain')} "
                      f"guard={f.get('skin_guard_scale')} soften={f.get('edge_soften_sigma')} "
                      f"grain+={f.get('grain_added')}", flush=True)
            out_file.write_text(json.dumps(data, indent=1), encoding="utf-8")   # after every photo (see edge_debug)
            print(f"{'':22} {model:24} {time.perf_counter() - t:.1f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
