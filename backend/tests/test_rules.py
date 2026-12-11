"""Tests for the country rules loader (engine/rules.py) and the /api rule endpoints."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from engine.rules import (
    DEFAULT_RULES_DIR,
    Output,
    RulesError,
    load_country_files,
    load_rules,
)


# ----------------------------------------------------------------- helpers

def _valid_country() -> dict:
    """A known-good rule file (ca.json) as a dict, to break in individual tests."""
    return json.loads((DEFAULT_RULES_DIR / "ca.json").read_text(encoding="utf-8"))


def _write(folder, name: str, data) -> None:
    text = data if isinstance(data, str) else json.dumps(data)
    (folder / name).write_text(text, encoding="utf-8")


def _print_output(width_mm, height_mm, dpi) -> Output:
    return Output(id="print", kind="print", crop=True, formats=["jpg"],
                  width_mm=width_mm, height_mm=height_mm, dpi=dpi)


# ------------------------------------------------------ real rule files

def test_all_files_load_into_nine_documents():
    countries = load_country_files()
    assert len(countries) == 6
    assert len(load_rules()) == 9


def test_slugs_are_unique():
    slugs = [d.slug for c in load_country_files() for d in c.documents]
    assert len(slugs) == len(set(slugs))


def test_every_document_has_an_output():
    for doc in load_rules().values():
        assert len(doc.outputs) >= 1, doc.slug


def test_outfit_change_is_off_everywhere_for_now():
    assert not any(d.outfit_change_allowed for d in load_rules().values())


# ------------------------------------------------------------ pixel_size

def test_print_pixel_size_35x45_at_600dpi():
    # 35 / 25.4 * 600 = 826.8 -> 827;  45 / 25.4 * 600 = 1062.99 -> 1063
    assert _print_output(35, 45, 600).pixel_size() == (827, 1063)


def test_digital_pixel_size_returns_given_pixels():
    out = Output(id="d", kind="digital", crop=True, formats=["jpg"], width_px=630, height_px=810)
    assert out.pixel_size() == (630, 810)


def test_digital_with_only_minimum_returns_minimum():
    gb = load_rules()["gb-passport"]
    digital = next(o for o in gb.outputs if o.kind == "digital")
    assert digital.pixel_size() == (600, 750)


# ------------------------------------------------- broken files (temp folder)

def test_wrong_field_type_names_file_and_field(tmp_path):
    data = _valid_country()
    data["documents"][1]["head"]["height_pct"] = "big"
    _write(tmp_path, "bad.json", data)
    with pytest.raises(RulesError) as exc:
        load_country_files(tmp_path)
    msg = str(exc.value)
    assert "bad.json" in msg
    assert "head.height_pct" in msg
    assert "ca-passport" in msg  # the document is named too


def test_unknown_field_is_an_error(tmp_path):
    data = _valid_country()
    data["documents"][0]["head"]["heigth_pct"] = [1, 2]  # typo
    _write(tmp_path, "typo.json", data)
    with pytest.raises(RulesError, match=r"typo\.json.*heigth_pct"):
        load_country_files(tmp_path)


def test_missing_field_is_an_error(tmp_path):
    data = _valid_country()
    del data["documents"][0]["glasses"]
    _write(tmp_path, "missing.json", data)
    with pytest.raises(RulesError, match=r"missing\.json.*glasses"):
        load_country_files(tmp_path)


def test_invalid_json_names_file(tmp_path):
    _write(tmp_path, "broken.json", "{ not json")
    with pytest.raises(RulesError, match=r"broken\.json"):
        load_country_files(tmp_path)


def test_empty_folder_is_an_error(tmp_path):
    with pytest.raises(RulesError, match="no rule files"):
        load_country_files(tmp_path)


def test_duplicate_slug_across_files(tmp_path):
    data = _valid_country()
    _write(tmp_path, "a.json", data)
    _write(tmp_path, "b.json", data)
    with pytest.raises(RulesError, match=r"b\.json.*duplicate slug 'ca-visitor-visa'.*a\.json"):
        load_country_files(tmp_path)


def test_print_output_without_dpi_is_an_error(tmp_path):
    data = _valid_country()
    del data["documents"][1]["outputs"][0]["dpi"]
    _write(tmp_path, "nodpi.json", data)
    with pytest.raises(RulesError, match=r"nodpi\.json.*outputs\[0\].*dpi"):
        load_country_files(tmp_path)


# ------------------------------------------------- consistency checks

def test_height_pct_min_must_be_below_max(tmp_path):
    data = _valid_country()
    data["documents"][1]["head"]["height_pct"] = [60.0, 50.0]
    data["documents"][1]["head"]["height_mm"] = None  # isolate this check
    _write(tmp_path, "x.json", data)
    with pytest.raises(RulesError, match=r"ca-passport: head\.height_pct must be"):
        load_country_files(tmp_path)


def test_height_pct_must_be_within_0_and_100(tmp_path):
    data = _valid_country()
    data["documents"][1]["head"]["height_pct"] = [50.0, 120.0]
    data["documents"][1]["head"]["height_mm"] = None
    _write(tmp_path, "x.json", data)
    with pytest.raises(RulesError, match=r"ca-passport: head\.height_pct must be"):
        load_country_files(tmp_path)


def test_height_mm_must_match_height_pct(tmp_path):
    data = _valid_country()
    # ca-passport: 31 mm of 70 mm = 44.3%; claim 40% instead.
    data["documents"][1]["head"]["height_pct"] = [40.0, 51.4]
    _write(tmp_path, "x.json", data)
    with pytest.raises(RulesError, match=r"ca-passport: head\.height_mm min 31 mm = 44\.3%"):
        load_country_files(tmp_path)


def test_height_mm_within_tolerance_is_accepted(tmp_path):
    data = _valid_country()
    # 44.29% computed; 44.4 is 0.11 away -> inside the 0.2 tolerance.
    data["documents"][1]["head"]["height_pct"] = [44.4, 51.4]
    _write(tmp_path, "x.json", data)
    load_country_files(tmp_path)


def test_no_edits_means_no_background_target(tmp_path):
    data = _valid_country()
    data["documents"][0]["background"]["target"] = "#FFFFFF"  # edits_allowed is false
    _write(tmp_path, "x.json", data)
    with pytest.raises(RulesError, match=r"ca-visitor-visa: edits_allowed is false"):
        load_country_files(tmp_path)


def test_failed_check_names_the_document_not_just_the_file(tmp_path):
    data = _valid_country()
    bad = copy.deepcopy(data["documents"][1])
    bad["slug"] = "ca-test"
    bad["background"]["target"] = "#FFFFFF"
    data["documents"].append(bad)
    _write(tmp_path, "x.json", data)
    with pytest.raises(RulesError) as exc:
        load_country_files(tmp_path)
    assert "ca-test" in str(exc.value)
    assert "ca-passport:" not in str(exc.value)


# ------------------------------------------------------------------ API

@pytest.fixture
def client():
    # `with` runs the app's lifespan, which loads the rules into memory.
    with TestClient(app) as c:
        yield c


def test_api_countries(client):
    resp = client.get("/api/countries")
    assert resp.status_code == 200
    countries = resp.json()
    assert len(countries) == 6
    assert sum(len(c["documents"]) for c in countries) == 9

    ca = next(c for c in countries if c["code"] == "CA")
    assert ca["name"] == "Canada"
    assert {d["slug"] for d in ca["documents"]} == {"ca-passport", "ca-visitor-visa"}
    passport = next(d for d in ca["documents"] if d["slug"] == "ca-passport")
    assert passport == {"slug": "ca-passport", "name": "Canadian Passport", "doc_type": "passport"}


def test_api_document(client):
    resp = client.get("/api/documents/ca-passport")
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["slug"] == "ca-passport"
    assert doc["head"]["height_pct"] == [44.3, 51.4]
    assert doc["outputs"][0]["width_mm"] == 50
    assert doc["outfit_change_allowed"] is False
    # Edits not allowed: the customer is told before the photo that the wall must be right.
    assert doc["background_notice"].startswith("The background can't be changed for this document")
    assert "plain light-coloured wall" in doc["background_notice"]       # CA: white or light


def test_api_document_with_background_replaced_has_no_notice(client):
    assert client.get("/api/documents/in-passport").json()["background_notice"] is None


def test_api_document_has_no_studio_framing_normally(client):
    assert client.get("/api/documents/in-passport").json()["studio"] is None


def test_api_document_gives_studio_framing_in_demo_studio_mode(client, monkeypatch):
    # The camera guide frames for the studio crop, with the server's own numbers.
    from app.config import get_settings
    from engine import config as engine_config
    monkeypatch.setattr(get_settings(), "demo_studio", True)
    doc = client.get("/api/documents/ca-passport").json()
    assert doc["studio"] == {"head_pct": list(engine_config.STUDIO_HEAD_PCT),
                             "head_pct_max": engine_config.STUDIO_HEAD_PCT_MAX,
                             "top_margin_pct": engine_config.STUDIO_TOP_MARGIN_PCT,
                             "background": engine_config.STUDIO_BACKGROUND,
                             "aspect": list(engine_config.STUDIO_ASPECT),
                             "camera_head_pct": engine_config.STUDIO_CAMERA_HEAD_PCT,
                             "closer_below_pct": engine_config.STUDIO_CAMERA_CLOSER_PCT,
                             "back_above_pct": engine_config.STUDIO_CAMERA_BACK_PCT,
                             "room_head_pct": engine_config.STUDIO_CAMERA_ROOM_PCT}
    # Studio mode replaces every background with white: no "your wall must be right" notice.
    assert doc["background_notice"] is None


def test_api_unknown_document_is_404(client):
    resp = client.get("/api/documents/xx-nope")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Unknown document: xx-nope"}
