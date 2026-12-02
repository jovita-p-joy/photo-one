"""Engine command line, for trying the engine on a photo by hand.

From backend/:
    python -m engine.cli face <image> [--out debug.png]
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.cli", description="Photo One engine tools")
    sub = parser.add_subparsers(dest="command", required=True)

    face = sub.add_parser("face", help="measure the face in a photo")
    face.add_argument("image", help="path to a JPEG/PNG photo")
    face.add_argument("--out", help="save a debug image with the measurements drawn on it")
    face.set_defaults(func=cmd_face)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
