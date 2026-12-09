r"""Demo studio mode, three retouch strengths side by side -> eval\edge_debug\studio\.

From backend\ (PowerShell), after edge_debug.py has saved the final model's masks:
    python scripts\studio_debug.py
    python scripts\quality_gallery.py        (the "Demo studio mode" section at the top)

For every example photo with a saved 8-bit BiRefNet mask: the in-passport digital output
(630 x 810) as the normal document file, and in studio mode at each strength in
STUDIO_RETOUCH_STRENGTHS. Reuses the saved masks (no model run). Writes one PNG per variant
and studio.json (head %, verdict, retouch report, face box for the zoom).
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
from finish_debug import analysis_from_saved  # noqa: E402

OUT = BACKEND / "eval" / "edge_debug" / "studio"
MODEL = "birefnet-portrait-int8"     # the final (paid) files' model
DOC = "in-passport"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", help="photo stems (default: all edge_debug examples)")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    doc = documents_from_disk()[DOC]
    variants = [None] + list(config.STUDIO_RETOUCH_STRENGTHS)
    data: dict = {}
    for p in example_paths():
        if args.only and p.stem not in args.only:
            continue
        an = analysis_from_saved(p, MODEL)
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
