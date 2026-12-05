"""Signed URLs and the payment gate on final files."""
import io
from urllib.parse import parse_qs, urlparse

import pytest
from PIL import Image

from conftest import create_order, jpeg_bytes, pay, process, upload
from test_jobs import fake_compute

from app import signing
from app.database import SessionLocal
from app.models import Photo


@pytest.fixture
def processed_order(client, db):
    """A guest order whose photo was processed (fake engine) with status final."""
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("final"))
    return order


def photo_of(order_id, kind) -> Photo:
    with SessionLocal() as s:
        return s.query(Photo).filter_by(order_id=order_id, kind=kind).first()


def signed(file_id, ttl=300) -> str:
    exp, sig = signing.sign(file_id, ttl)
    return f"/api/files/{file_id}?exp={exp}&sig={sig}"


def test_before_payment_only_previews_are_listed(client, processed_order):
    files = client.get(f"/api/orders/{processed_order['id']}/files").json()
    assert files["paid"] is False and files["finals"] == []
    assert len(files["previews"]) == 1
    r = client.get(files["previews"][0]["url"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "private, no-store"
    listed = files["previews"][0]
    assert Image.open(io.BytesIO(r.content)).size == (listed["width_px"], listed["height_px"]) == (800, 1000)


def test_files_carry_the_head_size_guides(client, processed_order):
    # From the engine report of the same upload (fake engine: one "print" output).
    files = client.get(f"/api/orders/{processed_order['id']}/files").json()
    assert files["guides"] == {"print": {"top_min": 0.06, "top_max": 0.16, "top": 0.1, "chin": 0.86}}


def test_files_without_a_checked_photo_have_no_guides(client, db):
    order = create_order(client)
    assert client.get(f"/api/orders/{order['id']}/files").json()["guides"] == {}


def test_signed_url_works_without_a_session(client, make_client, processed_order):
    url = client.get(f"/api/orders/{processed_order['id']}/files").json()["previews"][0]["url"]
    assert make_client().get(url).status_code == 200  # the URL itself is the permission


def test_expired_url_is_refused(client, processed_order):
    preview = photo_of(processed_order["id"], "preview_watermarked")
    assert client.get(signed(preview.id, ttl=-5)).status_code == 403


def test_tampered_urls_are_refused(client, processed_order):
    url = client.get(f"/api/orders/{processed_order['id']}/files").json()["previews"][0]["url"]
    q = parse_qs(urlparse(url).query)
    file_id = urlparse(url).path.rsplit("/", 1)[1]
    exp, sig = int(q["exp"][0]), q["sig"][0]
    # a later expiry with the old signature
    assert client.get(f"/api/files/{file_id}?exp={exp + 3600}&sig={sig}").status_code == 403
    # a changed signature
    bad = ("0" if sig[0] != "0" else "1") + sig[1:]
    assert client.get(f"/api/files/{file_id}?exp={exp}&sig={bad}").status_code == 403
    # the preview's signature used for another file (the final photo)
    final = photo_of(processed_order["id"], "processed")
    assert client.get(f"/api/files/{final.id}?exp={exp}&sig={sig}").status_code == 403


def test_unpaid_final_is_refused_even_with_a_valid_signature(client, processed_order):
    # e.g. a URL leaked or issued by mistake: the download route checks payment again
    final = photo_of(processed_order["id"], "processed")
    r = client.get(signed(final.id))
    assert r.status_code == 403 and "after payment" in r.json()["detail"]


def test_original_is_never_served(client, processed_order):
    original = photo_of(processed_order["id"], "original")
    assert client.get(signed(original.id)).status_code == 403
    pay(client, processed_order["id"])
    assert client.get(signed(original.id)).status_code == 403


def test_after_payment_finals_download(client, processed_order):
    pay(client, processed_order["id"])
    files = client.get(f"/api/orders/{processed_order['id']}/files").json()
    assert files["paid"] is True and len(files["finals"]) == 1
    r = client.get(files["finals"][0]["url"])
    assert r.status_code == 200 and r.content[:3] == b"\xff\xd8\xff"
    assert r.headers["content-disposition"].startswith("attachment;")


def test_other_customer_cannot_list_files(make_client, processed_order):
    assert make_client().get(f"/api/orders/{processed_order['id']}/files").status_code == 401
    other = make_client()
    create_order(other, email="other@example.com")
    assert other.get(f"/api/orders/{processed_order['id']}/files").status_code == 404


def test_signing_unit():
    exp, sig = signing.sign("abc", 60, now=1000)
    assert exp == 1060
    assert signing.verify("abc", exp, sig, now=1059)
    assert not signing.verify("abc", exp, sig, now=1061)       # expired
    assert not signing.verify("abd", exp, sig, now=1000)       # other file
    assert not signing.verify("abc", exp + 1, sig, now=1000)   # other expiry
