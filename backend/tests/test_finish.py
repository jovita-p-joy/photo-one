"""Tests for engine/finish.py (studio finish). Synthetic scenes only: no models needed.

Scene: a light wall, a "person" (a disc with a skin-coloured face area and some sensor noise)
with a soft-edged alpha, and a fake face whose landmarks are an ellipse inside the disc.
"""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from engine import config
from engine.face import Box
from engine.finish import (
    edge_sigma, finish_source, linear_to_srgb, noise_sigma, sharpen_output, srgb_to_linear,
)
from engine.pipeline import documents_from_disk, finishing

H = W = 320
CX, CY, R = 160, 170, 110


def _face(cx=CX, cy=CY - 10, rx=45, ry=60):
    t = np.linspace(0, 2 * np.pi, 60, endpoint=False)
    pts = [(cx + rx * np.cos(a), cy + ry * np.sin(a), 0.0) for a in t]
    return SimpleNamespace(box=Box(cx - rx, cy - ry, 2 * rx, 2 * ry), landmarks=pts)


def _scene(wall=(200, 190, 170), person=(150, 110, 90), noise=4.0, seed=0, edge_blur=1.0):
    """(image uint8, alpha float32, foreground 0-1). Foreground = the image itself (as
    estimate_foreground leaves it away from the edge)."""
    rng = np.random.default_rng(seed)
    mask = np.zeros((H, W), np.float32)
    cv2.circle(mask, (CX, CY), R, 1.0, -1)
    alpha = cv2.GaussianBlur(mask, (0, 0), edge_blur) if edge_blur else mask
    alpha[alpha < 1e-3] = 0.0
    img = np.empty((H, W, 3), np.float32)
    img[:] = wall
    img = img * (1 - alpha[..., None]) + np.array(person, np.float32) * alpha[..., None]
    img += rng.normal(0, noise, img.shape)
    img = np.clip(np.rint(img), 0, 255).astype(np.uint8)
    return img, alpha, img.astype(np.float32) / 255.0


BOX = Box(0, 0, W, H)


def test_background_stays_exactly_the_target_colour():
    img, alpha, fg = _scene()
    for hexc, rgb in (("#FFFFFF", (255, 255, 255)), ("#EBEBEB", (235, 235, 235))):
        out, _ = finish_source(img, alpha, fg, _face(), BOX, hexc)
        far = cv2.erode((alpha == 0).astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
        assert far.sum() > 1000
        assert (out[far] == rgb).all(), "the background must be exactly the rule's colour"


def test_inputs_are_not_modified_and_result_is_repeatable():
    img, alpha, fg = _scene()
    copies = img.copy(), alpha.copy(), fg.copy()
    a, ra = finish_source(img, alpha, fg, _face(), BOX, "#FFFFFF")
    b, rb = finish_source(img, alpha, fg, _face(), BOX, "#FFFFFF")
    assert np.array_equal(a, b), "same photo -> same file (fixed grain seed)"
    for x, y in zip((img, alpha, fg), copies):
        assert np.array_equal(x, y)
    assert ra.to_dict()["exposure_gain"] == rb.to_dict()["exposure_gain"]


def test_no_reshaping_silhouette_unchanged():
    """The finish may soften the edge but never moves it: the 0.5 outline stays put."""
    img, alpha, fg = _scene(edge_blur=0.6)
    out, rep = finish_source(img, alpha, fg, _face(), BOX, "#FFFFFF")
    # Person = clearly darker than white. Compare with the mask's own 0.5 outline.
    person_out = (out.astype(np.float32).mean(axis=2) < 240)
    person_in = alpha > 0.5
    differ = person_out ^ person_in
    assert differ.mean() < 0.005, f"silhouette changed on {differ.mean():.4%} of pixels"


def test_white_balance_from_a_light_greyish_wall_reduces_its_cast():
    img, alpha, fg = _scene(wall=(215, 200, 175))         # warm light: a nearly grey wall, tinted
    _, rep = finish_source(img, alpha, fg, _face(), BOX, "#FFFFFF")
    assert rep.wb_used
    r, g, b = rep.wb_gains
    assert r < 1.0 < b, "warm cast -> less red, more blue"
    assert all(abs(x - 1) <= config.FINISH_WB_MAX_GAIN + 0.02 for x in rep.wb_gains)


def test_coloured_wall_is_not_used_for_white_balance():
    img, alpha, fg = _scene(wall=(90, 140, 220))           # a blue wall: says nothing about the light
    _, rep = finish_source(img, alpha, fg, _face(), BOX, "#FFFFFF")
    assert not rep.wb_used
    assert rep.wb_gains == [1.0, 1.0, 1.0]


def test_exposure_only_lifts_and_is_capped():
    img, alpha, fg = _scene(person=(60, 45, 40), wall=(120, 118, 115))   # underexposed photo
    _, rep = finish_source(img, alpha, fg, _face(), BOX, "#FFFFFF")
    assert 1.0 <= rep.exposure_gain <= config.FINISH_EXPOSURE_MAX_GAIN
    img2, alpha2, fg2 = _scene(person=(250, 240, 235))                  # already bright
    _, rep2 = finish_source(img2, alpha2, fg2, _face(), BOX, "#FFFFFF")
    assert rep2.exposure_gain == 1.0, "never darkened"


@pytest.mark.parametrize("skin", [(60, 40, 30), (150, 110, 90), (230, 200, 185)])
def test_skin_tone_guard_limits_the_face_change(skin):
    """Dark, medium and light skin under a strong tint: the face changes at most the guard's
    limits (small tolerance for the uint8 rounding)."""
    img, alpha, fg = _scene(person=skin, wall=(225, 195, 160), noise=2.0)
    _, rep = finish_source(img, alpha, fg, _face(), BOX, "#FFFFFF")
    assert rep.skin_dL <= config.FINISH_SKIN_MAX_DL + 0.05
    assert rep.skin_dab <= config.FINISH_SKIN_MAX_DAB + 0.05


def test_colour_noise_reduced_brightness_detail_kept():
    img, alpha, fg = _scene(noise=0.0)
    rng = np.random.default_rng(1)
    chroma = rng.normal(0, 8, (H, W, 1)) * np.array([1.0, -1.0, 0.0])   # colour-only noise
    noisy = np.clip(img + chroma, 0, 255).astype(np.uint8)
    out, _ = finish_source(noisy, alpha, noisy.astype(np.float32) / 255, _face(), BOX, "#FFFFFF")
    face = np.zeros((H, W), np.uint8)
    cv2.ellipse(face, (CX, CY - 10), (30, 40), 0, 0, 360, 1, -1)
    face = face.astype(bool)

    def cr_std(x):
        return cv2.cvtColor(x, cv2.COLOR_RGB2YCrCb)[..., 1][face].std()

    assert cr_std(out) < 0.6 * cr_std(noisy)


def test_edge_sigma_measures_gaussian_blur():
    step = np.zeros((200, 200), np.float32)
    step[:, 100:] = 1.0
    mask = np.ones_like(step, bool)
    for s in (1.0, 2.0, 3.0):
        est = edge_sigma(cv2.GaussianBlur(step, (0, 0), s), mask)
        assert est == pytest.approx(s, abs=0.35), (s, est)


def test_noise_sigma_measures_noise():
    rng = np.random.default_rng(2)
    flat = (0.5 + rng.normal(0, 0.02, (200, 200))).astype(np.float32)
    est = noise_sigma(flat, np.ones_like(flat, bool))
    # The high-pass removes part of the noise (sigma 1 px blur keeps some of it): within 30 %.
    assert 0.014 <= est <= 0.026


def test_srgb_round_trip():
    x = np.linspace(0, 1, 256, dtype=np.float32)
    assert np.allclose(linear_to_srgb(srgb_to_linear(x)), x, atol=1e-5)


def test_sharpen_keeps_background_exact_and_flat_areas_unchanged():
    rgb = np.full((100, 100, 3), 255, np.uint8)
    rgb[20:80, 20:80] = (120, 100, 90)
    alpha = np.zeros((100, 100), np.float32)
    alpha[20:80, 20:80] = 1.0
    # A little Lanczos-like ringing tint in the background next to the person.
    rgb[18:20, 20:80] = (250, 250, 252)
    out = sharpen_output(rgb, alpha, (255, 255, 255))
    assert (out[alpha < config.FINISH_BG_EXACT_ALPHA] == 255).all()
    assert np.array_equal(out[40:60, 40:60], rgb[40:60, 40:60]), "flat skin: nothing to sharpen"


def test_sharpen_boosts_detail_inside_not_at_the_outline():
    rng = np.random.default_rng(3)
    rgb = np.full((120, 120, 3), 255, np.uint8)
    inner = np.where((np.arange(80)[:, None] // 4 + np.arange(80)[None] // 4) % 2, 140, 100)
    rgb[20:100, 20:100] = inner[..., None]
    alpha = np.zeros((120, 120), np.float32)
    alpha[20:100, 20:100] = 1.0
    out = sharpen_output(rgb, alpha, (255, 255, 255)).astype(np.float32)
    assert out[40:80, 40:80].std() > rgb[40:80, 40:80].astype(np.float32).std()
    # The outline row itself is not sharpened (it is inside the edge guard).
    assert np.array_equal(out[20, 30:90], rgb[20, 30:90].astype(np.float32))


def test_finish_only_for_documents_that_allow_edits():
    docs = documents_from_disk()
    on = {slug for slug, d in docs.items() if finishing(d)}
    assert on == {slug for slug, d in docs.items() if d.edits_allowed and d.background.target}
    assert not any(s.startswith(("ca-", "gb-", "us-")) for s in on)
    assert {"ae-visa", "eu-schengen-visa", "in-passport"} <= on


def test_grain_is_added_to_the_edge_band_when_the_photo_is_noisy(monkeypatch):
    img, alpha, _ = _scene(noise=6.0, edge_blur=3.0)
    smooth_fg = cv2.GaussianBlur(img, (0, 0), 3).astype(np.float32) / 255   # estimate: no grain
    out, rep = finish_source(img, alpha, smooth_fg, _face(), BOX, "#FFFFFF")
    assert rep.grain_added > 0.005 and rep.grain_added == rep.photo_grain
    monkeypatch.setattr(config, "FINISH_GRAIN_MAX_SIGMA", 0.0)              # grain off
    off, rep0 = finish_source(img, alpha, smooth_fg, _face(), BOX, "#FFFFFF")
    assert rep0.grain_added == 0.0
    diff = out.astype(np.float32) - off.astype(np.float32)
    mid = (alpha > 0.5) & (alpha < 0.95)
    # Grain of the photo's measured size, scaled by alpha in the composite (alpha 0.5-0.95).
    assert diff[mid].std() > 0.4 * rep.grain_added * 255
    assert (diff[alpha == 0] == 0).all(), "never on the background"


def test_edge_is_softened_when_the_photo_outline_is_softer_than_the_mask():
    """A soft (out-of-focus) photo with a crisp cut-out: the mask edge gets softer."""
    img, _, _ = _scene(noise=1.0, edge_blur=3.0, wall=(230, 230, 230), person=(60, 50, 45))
    crisp = np.zeros((H, W), np.float32)
    cv2.circle(crisp, (CX, CY), R, 1.0, -1)
    crisp = cv2.GaussianBlur(crisp, (0, 0), 0.6)
    crisp[crisp < 1e-3] = 0
    _, rep = finish_source(img, crisp, img.astype(np.float32) / 255, _face(), BOX, "#FFFFFF")
    assert rep.photo_edge_sigma is not None and rep.alpha_edge_sigma is not None
    assert rep.photo_edge_sigma > rep.alpha_edge_sigma + 1.0
    # Wanted: sqrt(photo^2 - alpha^2) ~ 2.5 px; capped at FINISH_EDGE_MAX_SIGMA_FACE face widths.
    cap = config.FINISH_EDGE_MAX_SIGMA_FACE * _face().box.width
    assert rep.edge_soften_sigma == pytest.approx(cap, rel=0.01)


def test_edge_not_softened_when_mask_matches_the_photo():
    img, alpha, _ = _scene(noise=1.0, edge_blur=1.0, wall=(230, 230, 230), person=(60, 50, 45))
    _, rep = finish_source(img, alpha, img.astype(np.float32) / 255, _face(), BOX, "#FFFFFF")
    assert rep.edge_soften_sigma < 0.6
