r"""Make the 8-bit (int8) copy of the BiRefNet background model, once.

From backend\:
    python scripts\quantize_model.py [--ops MatMul] [--src birefnet-portrait.onnx] [--dst birefnet-portrait-int8.onnx]

"Dynamic" quantization: the WEIGHTS of the chosen layer types are stored as 8-bit integers
(1/4 the size of 32-bit floats); the activations are scaled to 8-bit on the fly at run time.
No calibration photos are needed. BiRefNet's backbone is a Swin transformer, which is mostly
MatMul (matrix multiply) layers, so quantizing MatMul alone gives most of the saving; its
decoder is Conv layers, kept in float (ONNX Runtime's 8-bit Conv is often slower on CPU).

Needs the `onnx` package (tooling only; see requirements.txt). The result goes next to the
original in engine\models (gitignored) and is listed in engine/config.py BG_MODELS.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
MODELS = BACKEND / "engine" / "models"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default="birefnet-portrait.onnx")
    ap.add_argument("--dst", default="birefnet-portrait-int8.onnx")
    ap.add_argument("--ops", nargs="+", default=["MatMul"], help="layer types to quantize")
    args = ap.parse_args()
    from onnxruntime.quantization import QuantType, quantize_dynamic

    src, dst = MODELS / args.src, MODELS / args.dst
    if not src.exists():
        print(f"missing {src}: run scripts\\download_models.py first", file=sys.stderr)
        return 1
    t = time.perf_counter()
    # QInt8 weights (signed): the format ONNX Runtime's CPU kernels are fastest with on x86.
    # use_external_data_format: the weights are written to a side file (<dst>.data) instead
    # of one ~1 GB protobuf string, which ran out of memory on an 8 GB laptop. ONNX Runtime
    # loads the side file automatically (it must stay next to the .onnx file).
    quantize_dynamic(str(src), str(dst), weight_type=QuantType.QInt8, op_types_to_quantize=args.ops,
                     use_external_data_format=True)
    size = sum(p.stat().st_size for p in MODELS.glob(dst.name + "*"))  # .onnx + its .data file
    print(f"{dst.name}: {size / 1e6:.0f} MB (from {src.stat().st_size / 1e6:.0f} MB) "
          f"in {time.perf_counter() - t:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
