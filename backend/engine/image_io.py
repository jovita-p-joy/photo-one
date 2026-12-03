"""Load images for the engine as RGB numpy arrays."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError


class ImageLoadError(Exception):
    """The input is missing or is not an image Pillow can read."""


def _to_srgb(img: Image.Image, icc: bytes) -> Image.Image:
    """Convert an RGB image from its embedded colour profile to sRGB.

    Phones often save in a wider colour space (e.g. iPhone "Display P3"). The numbers then
    mean different colours than in sRGB, and our outputs are tagged sRGB (some offices
    require it), so the pixels are converted once here. An image already in sRGB, or with a
    profile Pillow cannot read, is returned unchanged.
    """
    from PIL import ImageCms

    try:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        if "srgb" in ImageCms.getProfileDescription(src).lower().replace(" ", ""):
            return img
        dst = ImageCms.createProfile("sRGB")
        return ImageCms.profileToProfile(img, src, dst, outputMode="RGB")
    except (ImageCms.PyCMSError, OSError, ValueError):
        return img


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
        icc = img.info.get("icc_profile")
        # convert("RGB") handles greyscale, palette, RGBA (alpha dropped) and CMYK.
        rgb = img.convert("RGB")
        if icc and img.mode in ("RGB", "RGBA"):
            rgb = _to_srgb(rgb, icc)
        return np.asarray(rgb, dtype=np.uint8).copy()
    except FileNotFoundError as e:
        raise ImageLoadError(f"Image file not found: {src}") from e
    except (UnidentifiedImageError, OSError) as e:
        raise ImageLoadError(f"Could not read the image: {e}") from e
