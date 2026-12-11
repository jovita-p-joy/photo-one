"""Download the models the engine needs into backend/engine/models/.

Usage (from backend/):  python scripts/download_models.py [--force] [--only NAME ...] [--studio]

The model files are large binaries, so they are gitignored and fetched with this script.
- face_landmarker.task      MediaPipe Face Landmarker (~4 MB)
- birefnet-portrait.onnx    background removal, default (~900 MB)
- isnet-general-use.onnx    background removal, alternative for comparison (~170 MB)

--studio: the demo studio portrait models, into STUDIO_MODELS_DIR (engine/config.py; default
F:\\photo-one-models, or the PHOTOONE_STUDIO_MODELS environment variable):
- gfpgan_1.4.onnx           GFPGAN v1.4 face restoration (Apache-2.0, TencentARC), ~340 MB
- real_esrgan_x2.onnx       Real-ESRGAN x2plus upscaler (BSD-3-Clause, xinntao), ~67 MB
- selfie_multiclass_256x256.tflite  MediaPipe selfie segmenter, 6 classes (hair, face skin,
                            body skin, clothes...; Apache-2.0), ~16 MB
GFPGAN / Real-ESRGAN: ONNX exports of the official weights published by the FaceFusion
project (so they run on onnxruntime, already a dependency, without PyTorch). Checked against
the CRC32 the publisher lists next to each file.
"""
import argparse
import hashlib
import sys
import urllib.request
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.config import STUDIO_MODELS_DIR  # noqa: E402

MODELS_DIR = Path(__file__).resolve().parent.parent / "engine" / "models"
_FF = "https://huggingface.co/facefusion/models-3.0.0/resolve/main/"
# name -> (url, crc32 or None)
STUDIO_MODELS = {
    "gfpgan_1.4.onnx": (_FF + "gfpgan_1.4.onnx", "5a6c6364"),
    "real_esrgan_x2.onnx": (_FF + "real_esrgan_x2.onnx", "36e700f7"),
    "selfie_multiclass_256x256.tflite": (
        "https://storage.googleapis.com/mediapipe-models/image_segmenter/"
        "selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite",
        None,
    ),
}

# name -> (url, md5 or None). The md5 values are the ones rembg itself checks for these
# files, so a corrupted or swapped download is caught. Google does not publish an md5 for
# the "latest" MediaPipe model, so that one is not checked.
MODELS = {
    # Official Google-hosted model (float16 = smaller file, same accuracy on CPU).
    "face_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
        "face_landmarker/float16/latest/face_landmarker.task",
        None,
    ),
    # rembg's release copies of BiRefNet (portrait-trained) and IS-Net (general use).
    "birefnet-portrait.onnx": (
        "https://github.com/danielgatis/rembg/releases/download/v0.0.0/BiRefNet-portrait-epoch_150.onnx",
        "c3a64a6abf20250d090cd055f12a3b67",
    ),
    "isnet-general-use.onnx": (
        "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx",
        "fc16ebd8b0c10d971d3513d564d01e29",
    ),
}


def file_hash(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def crc32(path: Path) -> str:
    c = 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            c = zlib.crc32(chunk, c)
    return f"{c & 0xFFFFFFFF:08x}"


def download(name: str, url: str, md5: str | None, force: bool, folder: Path = MODELS_DIR,
             crc: str | None = None) -> None:
    target = folder / name
    if target.exists() and not force:
        print(f"{name}: already present ({target.stat().st_size:,} bytes), skipping. Use --force to re-download.")
        return
    # Download to a .part file and rename at the end, so an interrupted download
    # never leaves a half-written file that looks like a real model.
    part = target.with_suffix(target.suffix + ".part")
    print(f"{name}: downloading {url}")
    try:
        urllib.request.urlretrieve(url, part)
        if md5 is not None:
            got = file_hash(part, "md5")
            if got != md5:
                raise RuntimeError(f"{name}: md5 mismatch (expected {md5}, got {got}); file discarded")
        if crc is not None:
            got = crc32(part)
            if got != crc:
                raise RuntimeError(f"{name}: crc32 mismatch (expected {crc}, got {got}); file discarded")
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    part.replace(target)
    print(f"{name}: saved {target} ({target.stat().st_size:,} bytes, sha256 {file_hash(target, 'sha256')})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="download again even if the file exists")
    parser.add_argument("--only", nargs="+", choices=sorted(MODELS), metavar="NAME",
                        help=f"download only these files ({', '.join(sorted(MODELS))})")
    parser.add_argument("--studio", action="store_true",
                        help=f"download the demo studio models into {STUDIO_MODELS_DIR} instead")
    args = parser.parse_args()
    if args.studio:
        STUDIO_MODELS_DIR.mkdir(parents=True, exist_ok=True)
        for name, (url, crc) in STUDIO_MODELS.items():
            download(name, url, None, args.force, STUDIO_MODELS_DIR, crc)
        return 0
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for name in args.only or MODELS:
        url, md5 = MODELS[name]
        download(name, url, md5, args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
