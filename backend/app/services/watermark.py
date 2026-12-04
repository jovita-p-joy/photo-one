"""Watermarked low-resolution previews, made on the server (CLAUDE.md rule 2: the browser never
gets an unwatermarked photo before payment).

The text ("PREVIEW · Photo One") is repeated in a diagonal grid over the whole photo, so it
cannot be cropped away, and the preview is small (preview_max_px on the long side) and
low JPEG quality, so it is useless as a passport photo even with the text removed.
"""
from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ANGLE_DEG = 30      # text slope
OPACITY = 0.38      # how strong the text is (0-1)


def make_preview(rgb: np.ndarray, text: str, max_px: int, quality: int) -> tuple[bytes, int, int]:
    """(JPEG bytes, width, height) of a downscaled, watermarked copy of an RGB array."""
    img = Image.fromarray(rgb).convert("RGB")
    img.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)  # keeps aspect; never enlarges
    w, h = img.size

    # Pillow's built-in scalable font: no font file to ship or find on the server.
    font = ImageFont.load_default(size=max(12, round(min(w, h) / 11)))
    left, top, right, bottom = font.getbbox(text)
    tw, th = right - left, bottom - top

    # Draw the grid on a square layer big enough to cover the photo after rotation
    # (its side = the photo's diagonal), then rotate it and cut out the middle.
    side = math.ceil(math.hypot(w, h))
    layer = Image.new("L", (side, side), 0)  # text mask: 255 where text is
    draw = ImageDraw.Draw(layer)
    step_x, step_y = tw + th * 2, th * 4
    for row, y in enumerate(range(0, side, step_y)):
        offset = (row % 2) * step_x // 2  # brick pattern: alternate rows shifted half a step
        for x in range(-step_x, side, step_x):
            draw.text((x + offset, y), text, fill=255, font=font)
    layer = layer.rotate(ANGLE_DEG, resample=Image.Resampling.BICUBIC)
    x0, y0 = (side - w) // 2, (side - h) // 2
    mask = layer.crop((x0, y0, x0 + w, y0 + h)).point(lambda v: int(v * OPACITY))

    # White text with a faint dark outline effect: visible on light and dark backgrounds.
    base = np.asarray(img, dtype=np.float32)
    m = np.asarray(mask, dtype=np.float32)[..., None] / 255.0
    shadow = np.asarray(mask.transform(mask.size, Image.Transform.AFFINE, (1, 0, -1, 0, 1, -1)),
                        dtype=np.float32)[..., None] / 255.0
    out = base * (1 - shadow * 0.6)          # darken just below-right of the text
    out = out * (1 - m) + 255.0 * m          # then the white text on top
    result = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))

    buf = io.BytesIO()
    result.save(buf, format="JPEG", quality=quality)
    return buf.getvalue(), w, h
