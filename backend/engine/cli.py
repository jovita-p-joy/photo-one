"""Engine command line, for trying the engine on a photo by hand.

From backend/:
    python -m engine.cli face <image> [--out debug.png]
    python -m engine.cli bg <image> --color "#FFFFFF" --out result.png [--model isnet-general-use]
    python -m engine.cli process <image> --doc <slug> --out-dir <folder> [--no-debug]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from PIL import Image


def _round(obj, digits: int = 3):
    """Round floats everywhere in a nested structure, so the JSON is easy to read."""
    if isinstance(obj, float):
        return round(obj, digits)
    if isinstance(obj, dict):
        return {k: _round(v, digits) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_round(v, digits) for v in obj]
    return obj


def cmd_face(args: argparse.Namespace) -> int:
    from engine.debug import draw_face_debug
    from engine.face import get_landmarker, measure_face
    from engine.image_io import ImageLoadError, load_image

    def ms(start: float) -> float:
        return round((time.perf_counter() - start) * 1000, 1)

    t = time.perf_counter()
    try:
        image = load_image(args.image)
    except ImageLoadError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    image_ms = ms(t)

    # Timed separately: the model loads once per process, not once per photo.
    t = time.perf_counter()
    get_landmarker()
    model_ms = ms(t)

    t = time.perf_counter()
    result = measure_face(image)
    measure_ms = ms(t)

    out = _round(result.to_dict(include_landmarks=False))
    out["timing_ms"] = {"load_image": image_ms, "load_model": model_ms, "measure_face": measure_ms}
    print(json.dumps(out, indent=2))

    if args.out:
        Image.fromarray(draw_face_debug(image, result)).save(args.out)
        print(f"debug image saved to {Path(args.out).resolve()}", file=sys.stderr)
    print(f"measure_face took {measure_ms} ms", file=sys.stderr)
    return 0


def cmd_bg(args: argparse.Namespace) -> int:
    """Remove the background, composite on --color, find the head top; save 3 images."""
    import numpy as np

    from engine.background import composite, estimate_foreground, get_bg_session, parse_hex, remove_background
    from engine.debug import draw_head_debug
    from engine.face import get_landmarker, measure_face
    from engine.head import measure_head_top
    from engine.image_io import ImageLoadError, load_image

    def ms(start: float) -> float:
        return round((time.perf_counter() - start) * 1000, 1)

    try:
        parse_hex(args.color)  # fail before the slow steps
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    timing: dict[str, float] = {}
    t = time.perf_counter()
    try:
        image = load_image(args.image)
    except ImageLoadError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    timing["load_image"] = ms(t)

    # Model loading is timed on its own: it happens once per process, not per photo.
    t = time.perf_counter()
    get_landmarker()
    get_bg_session(args.model)
    timing["load_models"] = ms(t)

    t = time.perf_counter()
    face = measure_face(image)
    timing["measure_face"] = ms(t)
    if face.face is None:
        print(f"error: {face.reason}", file=sys.stderr)
        return 1

    bg = remove_background(image, face, args.model)
    timing.update(bg.timing_ms)  # crop, model, upscale, cleanup

    t = time.perf_counter()
    fg = estimate_foreground(image, bg.alpha, bg.crop_box)
    timing["foreground"] = ms(t)

    t = time.perf_counter()
    result = composite(image, bg.alpha, fg, args.color)
    timing["composite"] = ms(t)

    t = time.perf_counter()
    head = measure_head_top(bg.alpha, face.face)
    timing["head"] = ms(t)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    mask_path = out.with_name(f"{out.stem}_mask.png")
    debug_path = out.with_name(f"{out.stem}_debug.png")
    Image.fromarray(result).save(out)
    Image.fromarray(np.rint(bg.alpha * 255).astype(np.uint8)).save(mask_path)
    Image.fromarray(draw_head_debug(result, face, head, bg)).save(debug_path)

    print(json.dumps(_round({
        "model": bg.model,
        "crop_box": vars(bg.crop_box),
        "flags": bg.flags.to_dict(),
        "head": head.to_dict(),
        "timing_ms": timing,
    }), indent=2))
    for p in (out, mask_path, debug_path):
        print(f"saved {p.resolve()}", file=sys.stderr)
    return 0


def save_result(result, out_dir: Path) -> list[Path]:
    """Write a pipeline.ProcessResult into out_dir: the output files, <id>_debug.png
    overlays, sheet.jpg + sheet.pdf, and report.json. Returns the paths written."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    def put(name: str, data: bytes) -> None:
        p = out_dir / name
        p.write_bytes(data)
        written.append(p)

    for f in result.files:
        put(f.filename, f.data)
    for output_id, rgb in result.debug.items():
        p = out_dir / f"{output_id}_debug.png"
        Image.fromarray(rgb).save(p)
        written.append(p)
    if result.sheet:
        put("sheet.jpg", result.sheet.jpeg)
        put("sheet.pdf", result.sheet.pdf)
    put("report.json", json.dumps(_round(result.report()), indent=2, ensure_ascii=False).encode("utf-8"))
    return written


def summary_line(result) -> str:
    """One line per document: OK, or which checks failed and what the customer is told."""
    if result.ok:
        heads = [f"{r.output_id} {r.measured['head_pct']:.1f}%" for r in result.reports if "head_pct" in r.measured]
        copies = f", sheet {result.sheet.copies} copies" if result.sheet else ""
        return f"OK    {result.document_slug}: head {', '.join(heads) or 'n/a'}{copies}"
    failed = result.failures or [c for r in result.reports for c in r.checks if not c.passed]
    why = "; ".join(f"{c.id}={c.value} ({c.message_for_user})" for c in failed)
    return f"FAIL  {result.document_slug}: {why}"


def cmd_process(args: argparse.Namespace) -> int:
    """Run the whole pipeline for one document and save everything to --out-dir."""
    from engine.image_io import ImageLoadError, load_image
    from engine.pipeline import analyse, get_document, process_document

    try:
        document = get_document(args.doc)
    except KeyError:
        print(f"error: unknown document '{args.doc}'", file=sys.stderr)
        return 2
    try:
        image = load_image(args.image)
    except ImageLoadError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    t = time.perf_counter()
    result = process_document(analyse(image, args.model), document, debug=not args.no_debug)
    seconds = time.perf_counter() - t
    paths = save_result(result, Path(args.out_dir))
    print(json.dumps(_round(result.report()), indent=2, ensure_ascii=False))
    for p in paths:
        print(f"saved {p.resolve()}", file=sys.stderr)
    print(summary_line(result) + f"  ({seconds:.1f} s)", file=sys.stderr)
    return 0 if result.ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.cli", description="Photo One engine tools")
    sub = parser.add_subparsers(dest="command", required=True)

    face = sub.add_parser("face", help="measure the face in a photo")
    face.add_argument("image", help="path to a JPEG/PNG photo")
    face.add_argument("--out", help="save a debug image with the measurements drawn on it")
    face.set_defaults(func=cmd_face)

    bg = sub.add_parser("bg", help="remove the background and find the top of the head")
    bg.add_argument("image", help="path to a JPEG/PNG photo")
    bg.add_argument("--color", default="#FFFFFF", help='new background colour, e.g. "#FFFFFF"')
    bg.add_argument("--out", required=True, help="result PNG; <out>_mask.png and <out>_debug.png are saved next to it")
    bg.add_argument("--model", default=None, help="background model (default: config.BG_MODEL)")
    bg.set_defaults(func=cmd_bg)

    proc = sub.add_parser("process", help="make one document's photo files, print sheet and report")
    proc.add_argument("image", help="path to a JPEG/PNG photo")
    proc.add_argument("--doc", required=True, help="document slug, e.g. in-passport")
    proc.add_argument("--out-dir", required=True, help="folder for the files, sheet, debug images and report.json")
    proc.add_argument("--no-debug", action="store_true", help="do not save <output>_debug.png overlays")
    proc.add_argument("--model", default=None, help="background model (default: config.BG_MODEL)")
    proc.set_defaults(func=cmd_process)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
