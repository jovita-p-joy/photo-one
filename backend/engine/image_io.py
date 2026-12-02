"""Load images for the engine as RGB numpy arrays."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError


class ImageLoadError(Exception):
    """The input is missing or is not an image Pillow can read."""


def load_image(src: str | Path | bytes) -> np.ndarray:
    """Load an image from a file path or raw bytes.

    Returns an H x W x 3 uint8 array in RGB order.
    Phones often store photos sideways with an EXIF "Orientation" tag saying how to
    turn them; exif_transpose applies that turn so the face is upright. (OpenCV's
    imread does not do this reliably, which is why we load with Pillow.)
    """
    try:
        if isinstance(src, (bytes, bytearray)):
            img = Image.open(io.BytesIO(src))
        else:
            img = Image.open(Path(src))
        img = ImageOps.exif_transpose(img)
        # convert("RGB") handles greyscale, palette, RGBA (alpha dropped) and CMYK.
        return np.asarray(img.convert("RGB"), dtype=np.uint8).copy()
    except FileNotFoundError as e:
        raise ImageLoadError(f"Image file not found: {src}") from e
    except (UnidentifiedImageError, OSError) as e:
        raise ImageLoadError(f"Could not read the image: {e}") from e
