"""Watermarked previews."""
import io

import numpy as np
from PIL import Image

from app.services.watermark import make_preview


def test_preview_is_small_and_marked():
    rgb = np.full((1200, 960, 3), 120, np.uint8)  # plain grey photo
    data, w, h = make_preview(rgb, "PREVIEW · Photo One", 600, 70)
    img = Image.open(io.BytesIO(data))
    assert img.format == "JPEG" and img.size == (w, h) == (480, 600)  # long side 600, aspect kept
    px = np.asarray(img.convert("L"), dtype=np.int16)
    # The text is drawn all over: many pixels are clearly lighter than the grey photo,
    # in every quarter of the image (so it can't be cropped away).
    for q in (px[:300, :240], px[:300, 240:], px[300:, :240], px[300:, 240:]):
        assert (q > 150).mean() > 0.02


def test_preview_never_enlarges():
    data, w, h = make_preview(np.zeros((100, 80, 3), np.uint8), "X", 600, 70)
    assert (w, h) == (80, 100)


def test_watermark_visible_on_white_and_on_black():
    # White text alone disappears on a white background; the dark edge must show there,
    # and the white letters must show on black.
    for colour, visible in ((255, lambda px: px < 200), (0, lambda px: px > 100)):
        data, _, _ = make_preview(np.full((1200, 960, 3), colour, np.uint8), "PREVIEW · Photo One", 600, 70)
        px = np.asarray(Image.open(io.BytesIO(data)).convert("L"), dtype=np.int16)
        assert visible(px).mean() > 0.03, f"watermark not visible on background {colour}"
