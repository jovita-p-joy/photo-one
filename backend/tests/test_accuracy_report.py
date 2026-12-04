"""Scoring logic of scripts/accuracy_report.py (pure functions; no photos or models needed)."""
import importlib.util
import sys
from pathlib import Path

from engine.checks import Check

# scripts/ is not a package: load the file as a module. It must be in sys.modules before it
# runs, because @dataclass looks its own module up there.
_path = Path(__file__).resolve().parent.parent / "scripts" / "accuracy_report.py"
_spec = importlib.util.spec_from_file_location("accuracy_report", _path)
ar = importlib.util.module_from_spec(_spec)
sys.modules["accuracy_report"] = ar
_spec.loader.exec_module(ar)


def test_normalise_id():
    assert ar.normalise_id("crop_space_top") == "crop_space"
    assert ar.normalise_id("crop_space_left") == "crop_space"
    assert ar.normalise_id("photo_print.jpg:pixel_size") == "pixel_size"
    assert ar.normalise_id("digital:file_size") == "file_size"
    assert ar.normalise_id("eyes_open") == "eyes_open"


def test_actual_checks_keeps_the_worst_level_per_id():
    got = ar.actual_checks([Check("crop_space_top", "fail", 1, 0, "m"), Check("crop_space_left", "pass", 0, 0, ""),
                            Check("pose", "warn", 1, 0, "p"), Check("pose", "pass", 0, 0, "")])
    assert got["crop_space"].level == "fail" and got["crop_space"].id == "crop_space_top"
    assert got["pose"].level == "warn"


def test_simple_verdict_counts_warn_as_usable():
    assert ar.simple_verdict("pass") == "pass"
    assert ar.simple_verdict("warn") == "pass"
    assert ar.simple_verdict("fail") == "fail"


def test_classify_all_four_outcomes():
    actual = {"eyes_open": Check("eyes_open", "fail", 0, 0, "m"),      # expected: true fail
              "background": Check("background", "fail", 0, 0, "m"),    # not expected: false fail
              "pose": Check("pose", "warn", 0, 0, "m"),                # expected but only warned: missed
              "sharpness": Check("sharpness", "pass", 0, 0, "")}       # true pass
    got = ar.classify({"eyes_open", "pose", "resolution"}, actual)     # resolution never ran: missed
    assert got == {"eyes_open": "true_fail", "background": "false_fail", "pose": "missed_fail",
                   "sharpness": "true_pass", "resolution": "missed_fail"}


def test_run_flags_a_rejected_good_photo():
    r = ar.Run("p.jpg", "edits", "x", "", "pass", set(), actual_verdict="fail",
               actual={"lighting": Check("lighting", "fail", 0.4, [0.45, 0.6], "m")})
    r.outcomes = ar.classify(r.expected_failed, r.actual)
    assert r.good_rejected and r.mismatch and not r.verdict_ok
    ok = ar.Run("p.jpg", "edits", "x", "", "pass", set(), actual_verdict="warn")
    assert ok.verdict_ok and not ok.good_rejected and not ok.mismatch


def test_classify_expected_warnings():
    """sidelit-style label: lighting expected to WARN (part 6b)."""
    warn = {"lighting": Check("lighting", "warn", 0.56, [0.45, 0.6], "m")}
    assert ar.classify(set(), warn, {"lighting"}) == {"lighting": "true_warn"}
    passed = {"lighting": Check("lighting", "pass", 0.8, [0.45, 0.6], "")}
    assert ar.classify(set(), passed, {"lighting"}) == {"lighting": "missed_warn"}
    failed = {"lighting": Check("lighting", "fail", 0.4, [0.45, 0.6], "m")}
    assert ar.classify(set(), failed, {"lighting"}) == {"lighting": "false_fail"}
    assert ar.classify(set(), {}, {"lighting"}) == {"lighting": "missed_warn"}         # never ran
    r = ar.Run("p.jpg", "edits", "x", "", "pass", set(), expected_warned={"lighting"}, actual_verdict="warn",
               actual=passed)
    r.outcomes = ar.classify(r.expected_failed, r.actual, r.expected_warned)
    assert r.verdict_ok and r.mismatch                     # right verdict, but the warning was missed
