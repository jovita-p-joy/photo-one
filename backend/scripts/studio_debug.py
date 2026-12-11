r"""Demo studio mode, three retouch strengths side by side -> eval\edge_debug\studio\.

From backend\ (PowerShell), after edge_debug.py has saved the final model's masks:
    python scripts\studio_debug.py
    python scripts\quality_gallery.py        (the "Demo studio mode" section at the top)

For every photo in eval\photos and eval\edge_debug\inputs: the in-passport digital output
(630 x 810) as the normal document file, and in studio mode at each strength in
STUDIO_RETOUCH_STRENGTHS. Reuses edge_debug's saved 8-bit BiRefNet masks; a photo without one
runs the model once (~1-2 min) and caches its mask here. Writes one PNG per variant and
studio.json (head %, verdict, retouch report, face box for the zoom).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from engine import config  # noqa: E402
from engine.pipeline import documents_from_disk, process_document  # noqa: E402

from edge_debug import example_paths  # noqa: E402  (same folder; same photos)
from finish_debug import AFTER, analysis_from_saved  # noqa: E402

OUT = BACKEND / "eval" / "edge_debug" / "studio"
MODEL = "birefnet-portrait-int8"     # the final (paid) files' model
DOC = "in-passport"


def _cache_mask(p: Path) -> str | None:
    """Run the final model once for a photo edge_debug has no mask for; cache it in OUT.
    If BiRefNet runs out of memory (it needs a few GB free), the fast isnet mask is used
    instead and the gallery says so. Returns the model whose mask is cached."""
    import numpy as np

    from engine.image_io import load_image
    from engine.pipeline import analyse
    for model in (MODEL, "isnet-general-use"):
        cached = OUT / f"{p.stem}__{model}__alpha.npy"
        if cached.exists():
            return model
        try:
            a = analyse(load_image(p), model)
        except Exception as e:  # noqa: BLE001 - out of memory: try the small model
            print(f"{p.stem:22} {model} failed ({type(e).__name__}); trying the next model")
            continue
        if a.bg is None:
            return None
        np.save(cached, a.bg.alpha)
        return model
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", help="photo stems (default: all edge_debug examples)")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    doc = documents_from_disk()[DOC]
    variants = [None] + list(config.STUDIO_RETOUCH_STRENGTHS)
    # Keep earlier results of photos not run this time (--only).
    old = OUT / "studio.json"
    data: dict = json.loads(old.read_text(encoding="utf-8")) if args.only and old.exists() else {}
    photos = example_paths()
    known = {p.stem for p in photos}
    photos += sorted(p for p in (BACKEND / "eval" / "photos").glob("*.jpg") if p.stem not in known)
    for p in photos:
        if args.only and p.stem not in args.only:
            continue
        model = MODEL
        if not (AFTER / f"{p.stem}__{MODEL}__alpha.npy").exists():
            model = _cache_mask(p)
            if model is None:
                print(f"{p.stem:22} skipped (no face)")
                continue
        folder = AFTER if (AFTER / f"{p.stem}__{model}__alpha.npy").exists() else OUT
        an = analysis_from_saved(p, model, folder=folder)
        if an is None:
            print(f"{p.stem:22} skipped (no saved {MODEL} mask or no face)")
            continue
        for v in variants:
            name = v or "normal"
            res = process_document(an, doc, studio=v)
            rep = next((r for r in res.reports if r.kind == "digital" and r.cropped), None)
            out = next((o for o in res.outputs if rep and o.output_id == rep.output_id), None)
            if out is None:
                print(f"{p.stem:22} {name:8} no output ({[c.id for c in res.failures]})")
                continue
            Image.fromarray(out.rgb).save(OUT / f"{p.stem}__{name}.png")
            m = rep.measured
            data.setdefault(p.stem, {})[name] = {
                "mask_model": model,
                "verdict": res.verdict, "head_pct": round(float(m.get("head_pct", 0)), 1),
                "guides": {k: round(float(m[k]), 1) for k in ("eye_x", "eye_y", "chin_y", "top_y") if k in m},
                "retouch": (res.finish or {}).get("studio"),
            }
            print(f"{p.stem:22} {name:8} {res.verdict:5} head {data[p.stem][name]['head_pct']}% "
                  f"{data[p.stem][name]['retouch'] or ''}", flush=True)
    (OUT / "studio.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"saved {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
