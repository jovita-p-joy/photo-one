"""POST /api/photos: type sniffing, limits, EXIF rotation, metadata stripping, rate limit."""
import io

import numpy as np
import pytest
from PIL import ExifTags, Image

from conftest import create_order, jpeg_bytes, upload

from app.config import get_settings
from app.database import SessionLocal
from app.models import Job, Order, Photo
from app.services.uploads import sniff_type


def stored_original(storage, photo_id) -> bytes:
    with SessionLocal() as s:
        return storage.open(s.get(Photo, photo_id).storage_key)


def test_good_jpeg_is_stored_and_queued(client, db):
    order = create_order(client)
    r = upload(client, order["id"], jpeg_bytes(80, 60))
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["attempt"] == 1 and body["job_status"] == "queued"
    with SessionLocal() as s:
        photo = s.get(Photo, body["photo_id"])
        assert photo.kind == "original" and (photo.width_px, photo.height_px) == (80, 60)
        job = s.query(Job).filter_by(photo_id=photo.id).one()
        assert job.status == "queued" and job.attempts == 0
        assert s.get(Order, order["id"]).status == "processing"
    assert stored_original(db, body["photo_id"])[:3] == b"\xff\xd8\xff"
    # the order now points at this photo for polling
    assert client.get(f"/api/orders/{order['id']}").json()["latest_photo_id"] == body["photo_id"]
    status = client.get(f"/api/photos/{body['photo_id']}").json()
    assert status["job"]["status"] == "queued" and status["report"] is None


def test_png_is_accepted(client):
    buf = io.BytesIO()
    Image.fromarray(np.zeros((30, 40, 4), np.uint8)).save(buf, format="PNG")  # RGBA: alpha dropped
    r = upload(client, create_order(client)["id"], buf.getvalue(), "p.png", "image/png")
    assert r.status_code == 202, r.text


def test_heic_is_accepted_and_stored_as_jpeg(client, db):
    import pillow_heif

    pillow_heif.register_heif_opener()
    buf = io.BytesIO()
    Image.fromarray(np.full((48, 64, 3), 90, np.uint8)).save(buf, format="HEIF")
    data = buf.getvalue()
    assert sniff_type(data) == "heif"
    # A wrong extension/content type must not matter: the bytes decide.
    r = upload(client, create_order(client)["id"], data, "IMG_0001.HEIC", "application/octet-stream")
    assert r.status_code == 202, r.text
    stored = stored_original(db, r.json()["photo_id"])
    img = Image.open(io.BytesIO(stored))
    assert img.format == "JPEG" and img.size == (64, 48)


def test_text_file_named_jpg_is_refused(client):
    r = upload(client, create_order(client)["id"], b"just some text, not a photo\n" * 50, "photo.jpg", "image/jpeg")
    assert r.status_code == 415
    assert "JPEG, PNG or HEIC" in r.json()["detail"]


def test_fake_jpeg_header_with_garbage_is_refused(client):
    r = upload(client, create_order(client)["id"], b"\xff\xd8\xff" + b"\x00garbage" * 100)
    assert r.status_code == 415


def test_too_large_file_is_refused(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "upload_max_mb", 0.05)  # 51 kB
    big = jpeg_bytes(400, 400, noise=True)
    assert len(big) > 0.05 * 1024 * 1024
    r = upload(client, create_order(client)["id"], big)
    assert r.status_code == 413
    with SessionLocal() as s:
        assert s.query(Photo).count() == 0


def test_too_many_pixels_is_refused_before_decoding(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "upload_max_pixels", 1000)
    r = upload(client, create_order(client)["id"], jpeg_bytes(100, 100))
    assert r.status_code == 413
    assert "too many pixels" in r.json()["detail"]


def test_exif_rotation_applied_and_gps_stripped(client, db):
    # Landscape pixels + "rotate 90° clockwise to display" (orientation 6), plus GPS and a
    # camera serial number: the classic phone photo.
    arr = np.zeros((40, 80, 3), np.uint8)
    arr[:, :40] = (255, 0, 0)  # left half red
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    exif[ExifTags.Base.Make] = "PhoneCo"
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[ExifTags.GPS.GPSLatitudeRef] = "N"
    gps[ExifTags.GPS.GPSLatitude] = (25.0, 12.0, 0.0)
    gps[ExifTags.GPS.GPSLongitudeRef] = "E"
    gps[ExifTags.GPS.GPSLongitude] = (55.0, 16.0, 0.0)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG", exif=exif, quality=95)
    src = buf.getvalue()
    # precondition: the upload really carries GPS
    assert Image.open(io.BytesIO(src)).getexif().get_ifd(ExifTags.IFD.GPSInfo)

    r = upload(client, create_order(client)["id"], src)
    assert r.status_code == 202, r.text
    stored = stored_original(db, r.json()["photo_id"])
    img = Image.open(io.BytesIO(stored))
    assert img.size == (40, 80)  # turned upright: now portrait
    # after a 90° clockwise turn, the red (old left) half is at the TOP
    px = np.asarray(img.convert("RGB"))
    assert px[10, 20, 0] > 200 and px[70, 20, 0] < 60
    # no metadata at all
    assert len(img.getexif()) == 0
    assert "exif" not in img.info and "xmp" not in img.info and "comment" not in img.info
    assert b"Exif" not in stored and b"PhoneCo" not in stored


def test_upload_needs_access_to_the_order(make_client):
    owner, other = make_client(), make_client()
    order = create_order(owner)
    create_order(other, email="other@example.com")
    assert upload(other, order["id"], jpeg_bytes()).status_code == 404
    assert upload(make_client(), order["id"], jpeg_bytes()).status_code == 401  # no session


def test_upload_rate_limit(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "upload_rate_per_user", 2)
    order = create_order(client)
    assert upload(client, order["id"], jpeg_bytes()).status_code == 202
    # order is now "processing": put it back so uploads are allowed (re-upload case)
    with SessionLocal() as s:
        s.get(Order, order["id"]).status = "reupload_requested"
        s.commit()
    assert upload(client, order["id"], jpeg_bytes()).status_code == 202
    r = upload(client, order["id"], jpeg_bytes())
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_upload_rate_limit_is_higher_in_development(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "upload_rate_per_user", 2)
    monkeypatch.setattr(s, "environment", "development")
    monkeypatch.setattr(s, "dev_upload_rate", 4)
    order = create_order(client)
    for _ in range(4):                     # over the production limit of 2, within the dev one
        assert upload(client, order["id"], jpeg_bytes()).status_code == 202
        with SessionLocal() as db:
            db.get(Order, order["id"]).status = "reupload_requested"
            db.commit()
    assert upload(client, order["id"], jpeg_bytes()).status_code == 429


def test_upload_rates_follow_the_environment(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "upload_rate_per_ip", 10)
    monkeypatch.setattr(s, "upload_rate_per_user", 10)
    monkeypatch.setattr(s, "dev_upload_rate", 200)
    for env, want in (("production", (10, 10)), ("test", (10, 10)), ("development", (200, 200))):
        monkeypatch.setattr(s, "environment", env)
        assert s.upload_rates() == want
    monkeypatch.setattr(s, "dev_upload_rate", 0)     # 0 = production limits in development too
    assert s.upload_rates() == (10, 10)


def test_no_upload_while_processing(client):
    order = create_order(client)
    assert upload(client, order["id"], jpeg_bytes()).status_code == 202
    assert upload(client, order["id"], jpeg_bytes()).status_code == 409


@pytest.mark.parametrize("data,expected", [
    (b"\xff\xd8\xff\xe0", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\x00\x00\x00\x18ftypmif1\x00\x00\x00\x00mif1heic", "heif"),
    (b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp41", None),  # MP4 video
    (b"GIF89a", None),
    (b"%PDF-1.7", None),
])
def test_sniff_type(data, expected):
    assert sniff_type(data) == expected
