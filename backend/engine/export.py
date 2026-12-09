"""Turn a cut-out (or a whole photo) into the output files: exact pixel size, DPI tag,
sRGB profile, and a file size inside the document's min_kb / max_kb.

- render_output:    crop: true outputs. Lanczos resize of the crop to the exact size.
- render_uncropped: crop: false outputs (UK digital). The whole photo, only scaled UP if it is
                    smaller than the minimum size; shrunk only if no JPEG quality meets max_kb.
- JPEG quality: binary search for the highest quality whose file is <= max_kb.

Pure engine code: returns bytes; nothing is written to disk here.
"""
from __future__ import annotations

import io
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
from PIL import Image

from engine import config
from engine.rules import Output


class FileSizeError(Exception):
    """No JPEG quality (and, for uncropped outputs, no allowed size) meets min_kb / max_kb."""

    def __init__(self, message: str, too_big: bool):
        super().__init__(message)
        self.too_big = too_big  # True: over max_kb; False: under min_kb


@dataclass
class EncodedFile:
    output_id: str
    format: str                    # "jpg" or "png"
    data: bytes = field(repr=False)
    size: tuple[int, int]          # (width, height) px
    dpi: int | None                # DPI tag written into the file (print outputs only)
    quality: int | None            # JPEG quality used; None for PNG

    @property
    def filename(self) -> str:
        return f"{self.output_id}.{self.format}"

    def to_dict(self) -> dict:
        return {
            "output_id": self.output_id, "format": self.format, "filename": self.filename,
            "size": list(self.size), "dpi": self.dpi, "quality": self.quality,
            "bytes": len(self.data),
        }


@dataclass
class Rendered:
    """One output: its final pixels (before encoding) and its encoded files."""
    output_id: str
    rgb: np.ndarray = field(repr=False)
    files: list[EncodedFile]


@lru_cache(maxsize=1)
def srgb_icc() -> bytes:
    """The sRGB ICC profile bytes embedded in every file, so viewers, printers and upload
    checks (US: "sRGB") read the colours as sRGB. load_image already converted to sRGB."""
    from PIL import ImageCms

    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def byte_limits(output: Output) -> tuple[int | None, int | None]:
    """(min_bytes, max_bytes) for an output; None = no limit. Each limit uses the stricter
    meaning of "KB" (see config.KB_BYTES_FOR_MIN / KB_BYTES_FOR_MAX)."""
    lo = output.min_kb * config.KB_BYTES_FOR_MIN if output.min_kb else None
    hi = output.max_kb * config.KB_BYTES_FOR_MAX if output.max_kb else None
    return lo, hi


def resize_lanczos(rgb: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Resize an RGB uint8 array to exactly (width, height) with Lanczos (sharpest of
    Pillow's filters, least blur when enlarging; no change if already that size)."""
    if (rgb.shape[1], rgb.shape[0]) == tuple(size):
        return rgb
    return np.asarray(Image.fromarray(rgb).resize(size, Image.Resampling.LANCZOS))


def _dpi_kw(dpi: int | None) -> dict:
    return {"dpi": (dpi, dpi)} if dpi else {}


def encode_jpeg(rgb: np.ndarray, quality: int, dpi: int | None = None) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb).save(
        buf, format="JPEG", quality=int(quality), subsampling=config.JPEG_SUBSAMPLING,
        icc_profile=srgb_icc(), **_dpi_kw(dpi),
    )
    return buf.getvalue()


def encode_png(rgb: np.ndarray, dpi: int | None = None) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="PNG", icc_profile=srgb_icc(), **_dpi_kw(dpi))
    return buf.getvalue()


def encode_jpeg_to_size(
    rgb: np.ndarray, min_bytes: int | None, max_bytes: int | None, dpi: int | None = None
) -> tuple[bytes, int]:
    """(JPEG bytes, quality): the HIGHEST quality in [JPEG_QUALITY_MIN, JPEG_QUALITY_MAX]
    whose file is <= max_bytes, and >= min_bytes.

    File size grows with quality, so binary search finds it in ~6 encodes instead of up to
    56. With no max, the top quality is used. If even that is under min_bytes (a very plain
    photo), qualities up to 100 are tried. Raises FileSizeError if nothing fits.
    """
    qmin, qmax = config.JPEG_QUALITY_MIN, config.JPEG_QUALITY_MAX
    best: tuple[bytes, int] | None = None
    if max_bytes is None:
        best = (encode_jpeg(rgb, qmax, dpi), qmax)
    else:
        lo, hi = qmin, qmax
        while lo <= hi:  # invariant: every quality < lo fits, every quality > hi does not
            q = (lo + hi) // 2
            data = encode_jpeg(rgb, q, dpi)
            if len(data) <= max_bytes:
                best, lo = (data, q), q + 1
            else:
                hi = q - 1
        if best is None:
            raise FileSizeError(
                f"over {max_bytes} bytes even at JPEG quality {qmin}", too_big=True
            )
    data, q = best
    if min_bytes is not None and len(data) < min_bytes:
        # Only reachable when the max is not what stopped us: try higher qualities.
        for q2 in range(q + 1, 101):
            d2 = encode_jpeg(rgb, q2, dpi)
            if max_bytes is not None and len(d2) > max_bytes:
                break
            if len(d2) >= min_bytes:
                return d2, q2
        raise FileSizeError(f"under {min_bytes} bytes even at the highest quality allowed", too_big=False)
    return data, q


def _encode_all(rgb: np.ndarray, output: Output, dpi: int | None) -> list[EncodedFile]:
    min_b, max_b = byte_limits(output)
    size = (rgb.shape[1], rgb.shape[0])
    files = []
    for fmt in output.formats:
        if fmt == "jpg":
            data, q = encode_jpeg_to_size(rgb, min_b, max_b, dpi)
            files.append(EncodedFile(output.id, "jpg", data, size, dpi, q))
        else:  # png: lossless; the rules only ask for it on print outputs (no kB limits)
            files.append(EncodedFile(output.id, "png", encode_png(rgb, dpi), size, dpi, None))
    return files


def output_dpi(output: Output) -> int | None:
    """DPI tag: the print resolution for print outputs; none for digital ones."""
    return output.dpi if output.kind == "print" else None


def render_output(cut: np.ndarray, output: Output,
                  after_resize: Callable[[np.ndarray], np.ndarray] | None = None) -> Rendered:
    """crop: true outputs. `cut` is apply_crop's box (source resolution, output aspect).
    after_resize: optional step on the exact-size pixels before encoding (the studio
    finish's sharpening: sharpening must come after the resize, or the resize undoes it)."""
    rgb = resize_lanczos(cut, output.pixel_size())
    if after_resize is not None:
        rgb = after_resize(rgb)
    return Rendered(output.id, rgb, _encode_all(rgb, output, output_dpi(output)))


def render_uncropped(image: np.ndarray, output: Output) -> Rendered:
    """crop: false outputs (UK digital: "do not crop; include head, shoulders and upper body").

    The whole photo is kept. It is enlarged (aspect kept) only if smaller than the minimum
    size. If no JPEG quality gets it under max_kb, it is shrunk in UNCROPPED_SHRINK_STEP
    steps, but never below the minimum size.
    """
    h, w = image.shape[:2]
    min_w, min_h = output.pixel_size()  # the minimum size for this kind of output
    up = max(1.0, min_w / w, min_h / h)
    size = (math.ceil(w * up), math.ceil(h * up))
    while True:
        rgb = resize_lanczos(image, size)
        try:
            return Rendered(output.id, rgb, _encode_all(rgb, output, output_dpi(output)))
        except FileSizeError as e:
            if not e.too_big:  # too SMALL: shrinking would only make it smaller
                raise
            smaller = (int(size[0] * config.UNCROPPED_SHRINK_STEP), int(size[1] * config.UNCROPPED_SHRINK_STEP))
            if smaller[0] < min_w or smaller[1] < min_h:
                raise
            size = smaller
