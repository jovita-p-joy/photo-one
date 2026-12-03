"""Tests for engine/image_io.py. Use generated images only (no model or photo needed)."""
import io

import numpy as np
import pytest
from PIL import Image

from engine.image_io import ImageLoadError, load_image

EXIF_ORIENTATION = 274  # standard EXIF tag number


def _jpeg_bytes(width: int, height: int, orientation: int | None = None) -> bytes:
    img = Image.new("RGB", (width, height), (200, 50, 50))
    exif = Image.Exif()
    if orientation is not None:
        exif[EXIF_ORIENTATION] = orientation
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


def test_returns_rgb_uint8_array():
    arr = load_image(_jpeg_bytes(40, 30))
    assert arr.shape == (30, 40, 3)
    assert arr.dtype == np.uint8
    r, g, b = arr[15, 20]
    assert r > 150 and g < 100 and b < 100  # red stays red: channel order is RGB


def test_exif_rotation_is_applied():
    # Orientation 6 = "rotate 90° clockwise to display": a 40x30 stored image shows as 30x40.
    arr = load_image(_jpeg_bytes(40, 30, orientation=6))
    assert arr.shape == (40, 30, 3)


def test_path_and_bytes_give_same_result(tmp_path):
    data = _jpeg_bytes(40, 30, orientation=6)
    path = tmp_path / "photo.jpg"
    path.write_bytes(data)
    assert np.array_equal(load_image(path), load_image(data))
    assert np.array_equal(load_image(str(path)), load_image(data))


def test_rgba_png_is_converted_to_rgb():
    buf = io.BytesIO()
    Image.new("RGBA", (10, 10), (0, 0, 255, 128)).save(buf, format="PNG")
    assert load_image(buf.getvalue()).shape == (10, 10, 3)


def _png_with_icc(icc: bytes) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 120, 240)).save(buf, format="PNG", icc_profile=icc)
    return buf.getvalue()


def test_srgb_tagged_image_is_unchanged():
    from PIL import ImageCms

    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    assert tuple(load_image(_png_with_icc(srgb))[0, 0]) == (10, 120, 240)


def test_non_srgb_profile_is_converted(monkeypatch):
    """A profile not named sRGB goes through the conversion. (No Display P3 profile ships
    with Pillow, so the sRGB one is relabelled: the conversion is then ~identity.)"""
    from PIL import ImageCms

    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    calls = []
    real = ImageCms.profileToProfile
    monkeypatch.setattr(ImageCms, "getProfileDescription", lambda p: "Display P3")
    monkeypatch.setattr(ImageCms, "profileToProfile", lambda *a, **k: calls.append(1) or real(*a, **k))
    out = load_image(_png_with_icc(srgb))
    assert calls and out.shape == (8, 8, 3)
    assert np.abs(out[0, 0].astype(int) - (10, 120, 240)).max() <= 2


def test_unreadable_profile_is_ignored():
    assert tuple(load_image(_png_with_icc(b"not a profile"))[0, 0]) == (10, 120, 240)


def test_garbage_bytes_raise_clear_error():
    with pytest.raises(ImageLoadError, match="Could not read the image"):
        load_image(b"this is not an image")


def test_missing_file_raises_clear_error(tmp_path):
    with pytest.raises(ImageLoadError, match="not found"):
        load_image(tmp_path / "nope.jpg")
