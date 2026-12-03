"""Engine command line, for trying the engine on a photo by hand.

From backend/:
    python -m engine.cli face <image> [--out debug.png]
    python -m engine.cli bg <image> --color "#FFFFFF" --out result.png [--model isnet-general-use]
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

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
