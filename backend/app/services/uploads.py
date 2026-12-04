"""Check and clean an uploaded photo before it is stored.

1. The real type comes from the file's first bytes (magic numbers), never from the file name
   or the browser's Content-Type, which the uploader controls.
2. The pixel count is read from the header BEFORE decoding: a small file can declare a huge
   image (decompression bomb) that would use gigabytes of memory once decoded.
3. The EXIF orientation is applied (phones save photos sideways plus a "rotate" tag), the
   colours are converted to sRGB, and a brand-new JPEG is written from the pixels alone, so
   no metadata at all (GPS position, camera serial, date, XMP, comments) survives.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

import numpy as np
import pillow_heif
from PIL import Image, ImageOps

from app.config import get_settings
from engine.image_io import _to_srgb

# Lets Pillow open HEIC/HEIF (iPhone default format). Registered once, at import.
pillow_heif.register_heif_opener()

# ISO-BMFF "ftyp" major/compatible brands that mean a HEIF still image.
HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"heif"}
# Our sniffed type -> the format name Pillow must report for the same file.
PIL_FORMATS = {"jpeg": {"JPEG", "MPO"}, "png": {"PNG"}, "heif": {"HEIF"}}
# MPO = a JPEG with extra frames (some phones' "depth" photos); the first frame is a normal JPEG.


class UploadError(Exception):
    """A refused upload. status: HTTP status code; message: safe to show the customer."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class CleanImage:
    jpeg: bytes          # the stored original: upright, sRGB, no metadata
    width: int
    height: int
    source_type: str     # "jpeg" | "png" | "heif"


def sniff_type(data: bytes) -> str | None:
    """'jpeg', 'png' or 'heif' from the file's magic bytes; None for anything else."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    # ISO-BMFF: 4-byte box size, then "ftyp", major brand (4 bytes), minor version (4 bytes),
    # then compatible brands (4 bytes each) up to the end of the ftyp box.
    if data[4:8] == b"ftyp":
        size = int.from_bytes(data[:4], "big")
        end = min(max(size, 16), len(data), 256)
        brands = {data[8:12]} | {data[i:i + 4] for i in range(16, end, 4)}
        if brands & HEIF_BRANDS:
            return "heif"
    return None


UNSUPPORTED = "Please upload a photo in JPEG, PNG or HEIC format."
TOO_MANY_PIXELS = "The photo has too many pixels. Please upload a smaller photo."


def clean_upload(data: bytes) -> CleanImage:
    s = get_settings()
    if len(data) > s.upload_max_bytes:
        raise UploadError(413, f"The file is too large. The maximum is {s.upload_max_mb:g} MB.")
    if not data:
        raise UploadError(400, "The file is empty.")
    kind = sniff_type(data)
    if kind is None:
        raise UploadError(415, UNSUPPORTED)

    try:
        img = Image.open(io.BytesIO(data))  # reads the header only; no pixels decoded yet
    except Image.DecompressionBombError:
        # Pillow's own, process-wide limit (~179 MP). We don't lower it globally (the engine
        # shares it); our stricter upload_max_pixels check follows.
        raise UploadError(413, TOO_MANY_PIXELS)
    except Exception:
        raise UploadError(415, UNSUPPORTED)
    if img.format not in PIL_FORMATS[kind]:
        # e.g. bytes that start like a JPEG but Pillow sees something else: refuse.
        raise UploadError(415, UNSUPPORTED)
    w, h = img.size
    if w * h > s.upload_max_pixels:
        raise UploadError(413, TOO_MANY_PIXELS)

    try:
        img.load()                          # decode now (size already checked)
        img = ImageOps.exif_transpose(img)  # apply the orientation tag to the pixels
        icc = img.info.get("icc_profile")
        rgb = img.convert("RGB")            # drops alpha; handles palette / greyscale / CMYK
        if icc and img.mode in ("RGB", "RGBA"):
            rgb = _to_srgb(rgb, icc)        # same colour handling as the engine's load_image
    except Image.DecompressionBombError:
        raise UploadError(413, TOO_MANY_PIXELS)
    except Exception:
        raise UploadError(415, "We could not read this photo. Please try another file.")

    # A fresh image from the pixels only: Image.fromarray carries no info/exif from the source.
    pixels = Image.fromarray(np.asarray(rgb, dtype=np.uint8))
    buf = io.BytesIO()
    # 4:4:4 (no colour subsampling) and q95: re-encoding loses as little as possible.
    pixels.save(buf, format="JPEG", quality=s.original_jpeg_quality, subsampling=0)
    return CleanImage(buf.getvalue(), pixels.width, pixels.height, kind)
