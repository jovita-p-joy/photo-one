"""Helpers of the engine step (app/services/processing.py) that need no engine run."""
from types import SimpleNamespace

import pytest

from app.services.processing import _eye_anchor, head_guides


def report(output_id, measured, threshold=None):
    """Stands in for engine.pipeline.OutputReport (only the fields head_guides reads)."""
    checks = [] if threshold is None else [SimpleNamespace(id="head_height_pct", threshold=threshold)]
    return SimpleNamespace(output_id=output_id, measured=measured, checks=checks)


def test_guides_band_follows_the_head_height_rule():
    # 1000 px tall, chin at 860, head top at 100: head = 76 %. Rule [70, 80] %:
    # the top may be anywhere from 860-800 = 60 px (80 %) to 860-700 = 160 px (70 %).
    m = {"height": 1000, "width": 800, "chin_y": 860.0, "top_y": 100.0}
    g = head_guides([report("print", m, [70.0, 80.0])], (50.0, 69.0))["print"]
    assert g == {"top_min": 0.06, "top_max": 0.16, "top": 0.1, "chin": 0.86}
    assert g["top_min"] <= g["top"] <= g["top_max"]  # the photo passes: its top is in the band


def test_guides_fall_back_to_the_rule_band():
    m = {"height": 1000, "chin_y": 860.0, "top_y": 100.0}
    g = head_guides([report("digital", m)], (70.0, 80.0))["digital"]
    assert (g["top_min"], g["top_max"]) == pytest.approx((0.06, 0.16))


def test_no_guides_for_outputs_without_a_measured_head():
    # an uncropped output (no chin/top measured), or no face found on the output
    reps = [report("print", {"height": 1000, "width": 800, "face_count": 0}),
            report("digital", {})]
    assert head_guides(reps, (70.0, 80.0)) == {}


def test_eye_anchor_is_a_fraction_of_the_output():
    assert _eye_anchor({"width": 800, "height": 1000, "eye_x": 400.0, "eye_y": 450.0}) == (0.5, 0.45)
    assert _eye_anchor({"width": 800, "height": 1000}) is None
