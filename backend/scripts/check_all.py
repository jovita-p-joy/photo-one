r"""Quality checks for every photo in a folder, for one document: one row per photo.

From backend\:
    python scripts\check_all.py <folder> --doc <slug> [--age under_1] [--csv out.csv] [--values]

Columns: photo, verdict, status, failed check ids, warned check ids. --values also prints
each check's measured value under the row (for tuning thresholds in engine/config.py).
--csv writes the same rows (plus every check's level and value as JSON) to a file.
Each photo is analysed once (face + background model, ~3 s).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))  # so `engine` imports work when run as a script

from engine.debug import _short  # noqa: E402
from engine.image_io import ImageLoadError, load_image  # noqa: E402
from engine.pipeline import analyse, get_document, process_document  # noqa: E402

PHOTO_TYPES = {".jpg", ".jpeg", ".png"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="folder of JPEG/PNG photos")
    parser.add_argument("--doc", required=True, help="document slug, e.g. us-passport")
    parser.add_argument("--age", choices=["under_10", "under_6", "under_1"], default=None)
    parser.add_argument("--csv", type=Path, help="also write the rows to this CSV file")
    parser.add_argument("--values", action="store_true", help="print every check's value under each row")
    args = parser.parse_args(argv)

    try:
        document = get_document(args.doc)
    except KeyError:
        print(f"error: unknown document '{args.doc}'", file=sys.stderr)
        return 2
    photos = sorted(p for p in args.folder.iterdir() if p.suffix.lower() in PHOTO_TYPES)
    if not photos:
        print(f"error: no photos in {args.folder}", file=sys.stderr)
        return 1

    rows = []
    name_w = max(len(p.name) for p in photos)
    print(f"{'PHOTO'.ljust(name_w)}  VERDICT  STATUS   FAILED / WARNED")
    for p in photos:
        try:
            image = load_image(p)
        except ImageLoadError as e:
            print(f"{p.name.ljust(name_w)}  error: {e}")
            continue
        r = process_document(analyse(image), document, age_group=args.age)
        failed = [c.id for c in r.quality if c.level == "fail"] + [c.id for c in r.failures]
        failed += [c.id for rep in r.reports for c in rep.checks if not c.passed]
        warned = [c.id for c in r.quality if c.level == "warn"]
        print(f"{p.name.ljust(name_w)}  {r.verdict.upper():7}  {r.status:7}  "
              f"{', '.join(failed) or '-'}" + (f"  / warn: {', '.join(warned)}" if warned else ""))
        if args.values:
            for c in r.quality:
                print(f"    {c.level:4}  {c.id:18} {_short(c.value)}")
        rows.append({"photo": p.name, "verdict": r.verdict, "status": r.status,
                     "failed": " ".join(failed), "warned": " ".join(warned),
                     "checks": json.dumps({c.id: [c.level, c.value] for c in r.quality})})

    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"saved {args.csv.resolve()}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
