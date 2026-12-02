"""Download the MediaPipe models the engine needs into backend/engine/models/.

Usage (from backend/):  python scripts/download_models.py [--force]

The model files are large binaries, so they are gitignored and fetched with this script.
"""
import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parent.parent / "engine" / "models"

# Official Google-hosted model (float16 = smaller file, same accuracy on CPU).
MODELS = {
    "face_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
        "face_landmarker/float16/latest/face_landmarker.task"
    ),
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(name: str, url: str, force: bool) -> None:
    target = MODELS_DIR / name
    if target.exists() and not force:
        print(f"{name}: already present ({target.stat().st_size:,} bytes), skipping. Use --force to re-download.")
        return
    # Download to a .part file and rename at the end, so an interrupted download
    # never leaves a half-written file that looks like a real model.
    part = target.with_suffix(target.suffix + ".part")
    print(f"{name}: downloading {url}")
    try:
        urllib.request.urlretrieve(url, part)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    part.replace(target)
    print(f"{name}: saved {target} ({target.stat().st_size:,} bytes, sha256 {sha256(target)})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="download again even if the file exists")
    args = parser.parse_args()
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for name, url in MODELS.items():
        download(name, url, args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
