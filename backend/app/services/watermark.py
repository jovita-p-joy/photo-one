"""Watermarked previews, made on the server (CLAUDE.md rule 2: the browser never gets an
unwatermarked photo before payment).

The text ("PREVIEW · Photo One") is repeated in a diagonal grid over the whole photo, so it
cannot be cropped away. The grid is light (few, well spaced repeats) so the customer can judge
the photo, but it is ANCHORED on the face: one line of text is centred on the eyes and the rows
above and below cross the forehead and the mouth/chin. A preview with the face covered is
useless as a passport photo, whatever its size.
"""
from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# ---- Tuning (all the watermark's knobs in one place) ----
ANGLE_DEG = 30          # text slope
FONT_DIV = 18           # font size = shorter side / FONT_DIV (bigger number = smaller text)
STEP_X = 1.6            # distance between repeats along a row, in text widths
STEP_Y = 6              # distance between rows, in text heights (~3 rows cross a passport head)
OPACITY = 0.45          # how strong the white letters are (0-1)
OUTLINE_OPACITY = 0.4   # how strong their dark edge is (0-1)
OUTLINE_GREY = 40       # colour of the edge (0 = black)


def make_preview(rgb: np.ndarray, text: str, max_px: int, quality: int,
                 anchor: tuple[float, float] | None = None) -> tuple[bytes, int, int]:
    """(JPEG bytes, width, height) of a downscaled, watermarked copy of an RGB array.

    anchor: (x, y) as fractions of the photo's width/height where one copy of the text is
    centred, normally the middle of the eyes. None = the photo's centre.
    """
    img = Image.fromarray(rgb).convert("RGB")
    img.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)  # keeps aspect; never enlarges
    w, h = img.size

    # Pillow's built-in scalable font: no font file to ship or find on the server.
    font = ImageFont.load_default(size=max(12, round(min(w, h) / FONT_DIV)))
    left, top, right, bottom = font.getbbox(text)
    tw, th = right - left, bottom - top

    # Draw the grid on a square layer big enough to cover the photo after rotation
    # (its side = the photo's diagonal), then rotate it and cut out the middle.
    side = math.ceil(math.hypot(w, h))
    x0, y0 = (side - w) // 2, (side - h) // 2   # where the photo sits in the layer
    c = side / 2                                # rotation centre

    # Where the anchor lands in the layer BEFORE rotation. Image.rotate turns the layer
    # counter-clockwise by ANGLE_DEG (y axis pointing down), so we turn the anchor back.
    ax, ay = anchor if anchor is not None else (0.5, 0.5)
    dx, dy = x0 + ax * w - c, y0 + ay * h - c
    t = math.radians(ANGLE_DEG)
    ux = c + dx * math.cos(t) - dy * math.sin(t)
    uy = c + dx * math.sin(t) + dy * math.cos(t)

    # Grid phase: one copy of the text has its centre exactly on (ux, uy).
    step_x, step_y = round(tw * STEP_X), round(th * STEP_Y)
    start_x = (ux - left - tw / 2) % step_x - step_x   # draw position (top-left of the text)
    start_y = (uy - top - th / 2) % step_y - step_y

    layer = Image.new("L", (side, side), 0)  # text mask: 255 where text is
    draw = ImageDraw.Draw(layer)
    y = start_y
    while y < side:
        x = start_x
        while x < side:
            draw.text((x, y), text, fill=255, font=font)
            x += step_x
        y += step_y
    layer = layer.rotate(ANGLE_DEG, resample=Image.Resampling.BICUBIC)
    letters = layer.crop((x0, y0, x0 + w, y0 + h))
    # The edge: the letters grown by ~1-2 px in every direction (a max filter).
    edge = letters.filter(ImageFilter.MaxFilter(3 if min(w, h) < 400 else 5))

    # White letters with a dark edge. White alone vanishes on a white background (at any
    # opacity) and dark alone vanishes on dark hair; the pair shows up on both.
    base = np.asarray(img, dtype=np.float32)
    m = np.asarray(letters, dtype=np.float32)[..., None] / 255.0 * OPACITY
    e = np.asarray(edge, dtype=np.float32)[..., None] / 255.0 * OUTLINE_OPACITY
    out = base * (1 - e) + OUTLINE_GREY * e  # dark edge first...
    out = out * (1 - m) + 255.0 * m          # ...then the white letters on top
    result = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))

    buf = io.BytesIO()
    result.save(buf, format="JPEG", quality=quality)
    return buf.getvalue(), w, h
