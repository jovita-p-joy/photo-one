"""Watermarked previews."""
import io

import numpy as np
from PIL import Image

from app.services.watermark import make_preview

TEXT = "PREVIEW · Photo One"


def _px(data: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(data)).convert("L"), dtype=np.int16)


def test_preview_is_resized_and_marked():
    rgb = np.full((1200, 960, 3), 120, np.uint8)  # plain grey photo
    data, w, h = make_preview(rgb, TEXT, 1000, 75)
    img = Image.open(io.BytesIO(data))
    assert img.format == "JPEG" and img.size == (w, h) == (800, 1000)  # long side 1000, aspect kept
    px = _px(data)
    # The text is drawn all over: some pixels are clearly lighter than the grey photo,
    # in every quarter of the image (so it can't be cropped away).
    for q in (px[:500, :400], px[:500, 400:], px[500:, :400], px[500:, 400:]):
        assert (q > 150).mean() > 0.005


def test_preview_never_enlarges():
    data, w, h = make_preview(np.zeros((100, 80, 3), np.uint8), "X", 1000, 75)
    assert (w, h) == (80, 100)


def test_watermark_visible_on_white_and_on_black():
    # White text alone disappears on a white background; the dark edge must show there,
    # and the white letters must show on black.
    for colour, visible in ((255, lambda px: px < 200), (0, lambda px: px > 80)):
        data, _, _ = make_preview(np.full((1200, 960, 3), colour, np.uint8), TEXT, 1000, 75)
        assert visible(_px(data)).mean() > 0.01, f"watermark not visible on background {colour}"


def test_watermark_is_centred_on_the_anchor():
    # One copy of the text is centred on the anchor (the eyes): text pixels right there.
    for anchor in ((0.5, 0.42), (0.4, 0.55)):
        data, w, h = make_preview(np.full((1200, 960, 3), 120, np.uint8), TEXT, 1000, 75, anchor=anchor)
        px = _px(data)
        x, y = round(anchor[0] * w), round(anchor[1] * h)
        assert (px[y - 25:y + 25, x - 60:x + 60] > 150).mean() > 0.03


def test_watermark_crosses_the_whole_face():
    # Lighter than before, but never a face without text: every horizontal band (1/10 of the
    # height) of a passport-sized face box around the eyes holds watermark pixels.
    data, w, h = make_preview(np.full((1200, 960, 3), 120, np.uint8), TEXT, 1000, 75, anchor=(0.5, 0.45))
    px = _px(data)
    face = px[round(0.15 * h):round(0.85 * h), round(0.3 * w):round(0.7 * w)]  # forehead..chin
    for band in np.array_split(face, 7):
        assert (band > 150).mean() > 0.002
