r"""The customer's watermarked previews, as the worker makes them -> eval\edge_debug\previews\.

From backend\ (PowerShell):
    python scripts\preview_debug.py                  (every photo in eval\edge_debug\inputs)
    python scripts\preview_debug.py --only phone_evening
    python scripts\preview_debug.py --from-db        (the rule as the database has it: what
                                                     orders get, e.g. after an admin edit)
    python scripts\quality_gallery.py                (the "Customer previews" section)

Runs app.services.processing.compute (the worker's process_photo step, with the preview
model) for the in-passport rule twice: DEMO_STUDIO off (normal document photo) and on (studio
framing + studio finish). Saves each watermarked preview JPEG and previews.json (verdict,
head-top guide, studio notice). This is what the browser gets before payment, so it shows
that studio mode reaches the preview, not only the paid files.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.config import get_settings  # noqa: E402
from app.services.processing import compute  # noqa: E402
from engine.pipeline import documents_from_disk  # noqa: E402

INPUTS = BACKEND / "eval" / "edge_debug" / "inputs"
OUT = BACKEND / "eval" / "edge_debug" / "previews"
DOC = "in-passport"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", help="photo stems (default: every photo in inputs)")
    ap.add_argument("--from-db", action="store_true", help="use the database's current rule, not the file")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    rule = documents_from_disk()[DOC].model_dump()
    if args.from_db:
        from sqlalchemy import select

        from app.database import SessionLocal
        from app.models import DocumentRule
        with SessionLocal() as s:
            rule = s.scalar(select(DocumentRule.rule).where(DocumentRule.slug == DOC))
    print(f"{DOC}: head {rule['head']['height_pct']} % ({'database' if args.from_db else 'rule file'})")
    settings = get_settings()
    old = OUT / "previews.json"
    data: dict = json.loads(old.read_text(encoding="utf-8")) if args.only and old.exists() else {}
    for p in sorted(INPUTS.glob("*.jpg")):
        if args.only and p.stem not in args.only:
            continue
        for mode, studio in (("normal", False), ("studio", True)):
            settings.demo_studio = studio          # what DEMO_STUDIO sets for the worker
            out = compute(p.read_bytes(), rule, "adult", settings.watermark_text,
                          settings.preview_max_px, settings.preview_jpeg_quality)
            # The first output's preview: the one the customer sees first (in-passport: print).
            prev = next((f for f in out.files if f.kind == "preview_watermarked"), None)
            if prev is None:
                print(f"{p.stem:22} {mode:7} no preview ({out.verdict})")
                continue
            # (prev is set from here on)
            (OUT / f"{p.stem}__{mode}.jpg").write_bytes(prev.data)
            data.setdefault(p.stem, {})[mode] = {"verdict": out.verdict, "rule_head_pct": rule["head"]["height_pct"],
                                                 "output": prev.output_id,
                                                 "guides": out.report["guides"].get(prev.output_id),
                                                 "studio_notice": out.report["studio_notice"]}
            print(f"{p.stem:22} {mode:7} {out.verdict:5} guides {data[p.stem][mode]['guides']}", flush=True)
    settings.demo_studio = False
    old.write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"saved {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
