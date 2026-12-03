r"""Run one photo through the pipeline for EVERY document in the rules.

From backend\:
    python scripts\process_all_docs.py <image> [--out eval\out]

Writes eval\out\<photo name>\<slug>\ for each document (output files, <id>_debug.png,
sheet.jpg, sheet.pdf, report.json), so runs on different photos do not overwrite each other.
<photo name> is the file name without its extension (classroom.jpg -> classroom). Prints one
OK/FAIL line per document. The photo is analysed once
(face + background, the slow part); each document then only crops, exports and verifies.
eval\out is gitignored: it contains real faces.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))  # so `engine` imports work when run as a script

from engine.cli import save_result, summary_line  # noqa: E402
from engine.image_io import ImageLoadError, load_image  # noqa: E402
from engine.pipeline import documents_from_disk, analyse, process_document  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image", help="path to a JPEG/PNG photo")
    parser.add_argument("--out", type=Path, default=BACKEND / "eval" / "out", help="output folder")
    parser.add_argument("--no-debug", action="store_true", help="do not save debug overlays")
    args = parser.parse_args(argv)

    try:
        image = load_image(args.image)
    except ImageLoadError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    t = time.perf_counter()
    analysis = analyse(image)
    print(f"analysed in {time.perf_counter() - t:.1f} s (includes loading the models)")

    # One folder per photo, so a run on another photo never overwrites this one.
    photo_dir = args.out / Path(args.image).stem
    failed = 0
    for slug, document in documents_from_disk().items():
        result = process_document(analysis, document, debug=not args.no_debug)
        save_result(result, photo_dir / slug)
        print(summary_line(result))
        failed += not result.ok
    print(f"\n{len(documents_from_disk()) - failed} OK, {failed} failed. Files in {photo_dir.resolve()}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
