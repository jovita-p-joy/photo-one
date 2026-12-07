"""End to end with the REAL engine: order -> upload -> worker -> report -> previews -> pay -> download.

Needs tests/fixtures/face_front.jpg and the models (scripts/download_models.py); skipped otherwise.
The worker runs inline (same process), with the default (fast) background model.
"""
import io
from pathlib import Path

import pytest
from PIL import Image

from conftest import PHOTO, create_order, pay, upload

from app.config import get_settings
from app.worker import InlineExecutor, run_once
from engine import config
from engine.background import bg_model_available

FIXTURE = Path(__file__).parent / "fixtures" / "face_front.jpg"

pytestmark = pytest.mark.skipif(
    not (FIXTURE.exists() and config.FACE_LANDMARKER_MODEL.exists() and bg_model_available()),
    reason=f"Needs {FIXTURE.name} (see fixtures/README.md) and the models (scripts/download_models.py)",
)


def test_full_flow_with_the_real_engine(client):
    order = create_order(client)
    r = upload(client, order["id"], FIXTURE.read_bytes())
    assert r.status_code == 202, r.text
    photo_id = r.json()["photo_id"]

    assert run_once(InlineExecutor(), job_types=PHOTO) is True

    status = client.get(f"/api/photos/{photo_id}").json()
    assert status["job"]["status"] == "done", status
    report = status["report"]
    assert report["status"] in ("final", "preview", "none")
    assert report["verdict"] in ("pass", "warn", "fail")
    assert report["checks"], "the report lists the checks"
    for c in report["checks"]:
        assert {"id", "passed", "value", "threshold", "message_for_user"} <= set(c)

    order_now = client.get(f"/api/orders/{order['id']}").json()
    files = client.get(f"/api/orders/{order['id']}/files").json()
    assert files["finals"] == []  # not paid
    if report["status"] == "none":
        pytest.skip("the fixture photo produced no outputs; nothing more to check")
    assert files["previews"], "one watermarked preview per output"
    preview = client.get(files["previews"][0]["url"])
    assert preview.status_code == 200
    assert max(Image.open(io.BytesIO(preview.content)).size) <= get_settings().preview_max_px
    # Head-size guides for each cropped output, as fractions of its height.
    for g in files["guides"].values():
        assert g["top_min"] < g["top_max"] < g["chin"] <= 1

    if report["status"] != "final":
        assert order_now["status"] == "reupload_requested"
        return
    assert order_now["status"] == "ready_for_payment"
    pay(client, order["id"])
    files = client.get(f"/api/orders/{order['id']}/files").json()
    if not files["paid"]:
        # a WARN verdict waits for an admin before the files are released
        assert report["verdict"] == "warn"
        return
    kinds = {(f["output_id"], f["format"]) for f in files["finals"]}
    assert kinds, "a paid order lists its final files"
    final = next(f for f in files["finals"] if f["format"] == "jpg" and f["output_id"] != "sheet")
    got = client.get(final["url"])
    assert got.status_code == 200
    # the final file is full size and NOT the preview
    assert Image.open(io.BytesIO(got.content)).size == (final["width_px"], final["height_px"])
    assert got.content != preview.content
