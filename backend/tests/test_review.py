"""Part 12: review before release (WARN waits, PASS releases), approve / reject, FAIL override."""
from sqlalchemy import select

from conftest import (checkout, create_order, jpeg_bytes, pay, process, send_emails, session_of, upload,
                      webhook)
from test_jobs import fake_compute

from app.database import SessionLocal
from app.models import AuditLog, EmailLog, Order, Photo, Review


def processed(client, mode) -> dict:
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute(mode))
    return order


def order_of(order_id) -> Order:
    with SessionLocal() as s:
        return s.get(Order, order_id)


def templates(order_id) -> list[str]:
    with SessionLocal() as s:
        return [e.template for e in s.scalars(select(EmailLog).where(EmailLog.order_id == order_id)
                                              .order_by(EmailLog.id))]


def test_pass_order_is_released_at_payment(client, admin, db):
    order = processed(client, "final")
    pay(client, order["id"])
    o = order_of(order["id"])
    assert o.status == "paid" and o.released_at is not None
    assert admin.get("/api/admin/review-queue").json()["total"] == 0
    assert "download_ready" in templates(order["id"])


def test_warn_order_waits_for_review(client, admin, db):
    order = processed(client, "warn")
    pay(client, order["id"])
    o = order_of(order["id"])
    assert o.status == "needs_review" and o.paid_at is not None and o.released_at is None
    files = client.get(f"/api/orders/{order['id']}/files").json()
    assert files["paid"] is False and files["finals"] == []          # files withheld
    queue = admin.get("/api/admin/review-queue").json()
    assert [i["id"] for i in queue["items"]] == [order["id"]]
    assert "download_ready" not in templates(order["id"])
    assert "payment_receipt" in templates(order["id"])

    r = admin.post(f"/api/admin/orders/{order['id']}/approve", json={"note": "looks fine"})
    assert r.status_code == 200 and r.json()["result"] == "released"
    assert client.get(f"/api/orders/{order['id']}/files").json()["paid"] is True
    assert "download_ready" in templates(order["id"])
    assert admin.get("/api/admin/review-queue").json()["total"] == 0
    with SessionLocal() as s:
        assert s.scalar(select(Review.decision)) == "approved"
        a = s.scalar(select(AuditLog))
        assert (a.action, a.before["status"], a.after["status"]) == ("order.approve", "needs_review", "paid")


def test_review_setting_off_releases_warn_at_once(client, admin, db):
    assert admin.put("/api/admin/settings/review_warn_before_release", json={"value": False}).status_code == 200
    order = processed(client, "warn")
    pay(client, order["id"])
    assert order_of(order["id"]).status == "paid"


def test_reject_sends_retake_email_with_checks_and_note(client, admin, db, emails_dir):
    order = processed(client, "warn")
    pay(client, order["id"])
    r = admin.post(f"/api/admin/orders/{order['id']}/reject", json={"note": "Your hair covers your eyes."})
    assert r.status_code == 200
    o = order_of(order["id"])
    assert o.status == "reupload_requested" and o.paid_at is not None  # paid stays paid
    send_emails()
    retake = [p for p in emails_dir.glob("*retake_needed*.html")]
    assert len(retake) == 1
    text = retake[0].read_text(encoding="utf-8")
    assert "Hold the camera still." in text and "Your hair covers your eyes." in text

    # the new photo of a PAID order goes straight to release (no second payment)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("final"))
    o = order_of(order["id"])
    assert o.status == "paid" and o.released_at is not None


def test_reject_needs_a_note(client, admin, db):
    order = processed(client, "warn")
    pay(client, order["id"])
    assert admin.post(f"/api/admin/orders/{order['id']}/reject", json={"note": " "}).status_code == 422


def test_paid_reupload_with_warn_waits_again(client, admin, db):
    order = processed(client, "warn")
    pay(client, order["id"])
    admin.post(f"/api/admin/orders/{order['id']}/reject", json={"note": "retake please"})
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("warn"))
    assert order_of(order["id"]).status == "needs_review"


def test_fail_override_with_outputs(client, admin, db):
    order = processed(client, "preview")
    assert client.post(f"/api/orders/{order['id']}/checkout", json={}).status_code == 409
    detail = admin.get(f"/api/admin/orders/{order['id']}").json()
    assert detail["can_override_fail"] is True
    # a note is required
    assert admin.post(f"/api/admin/orders/{order['id']}/approve", json={"note": ""}).status_code == 422
    r = admin.post(f"/api/admin/orders/{order['id']}/approve",
                   json={"note": "Shadow is from the hijab fold, face fully visible."})
    assert r.status_code == 200 and r.json()["result"] == "reprocessing"
    process(fake_compute("preview"))  # the engine runs again with force_final
    o = order_of(order["id"])
    assert o.status == "ready_for_payment" and o.verdict == "fail"
    with SessionLocal() as s:
        original = s.scalar(select(Photo).where(Photo.order_id == o.id, Photo.kind == "original"))
        assert original.approved_by is not None and original.approved_at is not None
        live = [p.kind for p in s.scalars(select(Photo).where(Photo.order_id == o.id,
                                                              Photo.deleted_at.is_(None)))]
        assert sorted(live) == ["original", "preview_watermarked", "processed"]  # one set only
        a = s.scalar(select(AuditLog))
        assert a.action == "order.approve" and "hijab" in a.note
    pay(client, order["id"])  # the customer can pay now, and gets the files at once
    o = order_of(order["id"])
    assert o.status == "paid" and o.released_at is not None


def test_fail_without_outputs_cannot_be_overridden(client, admin, db):
    order = processed(client, "none")
    assert admin.get(f"/api/admin/orders/{order['id']}").json()["can_override_fail"] is False
    r = admin.post(f"/api/admin/orders/{order['id']}/approve", json={"note": "please"})
    assert r.status_code == 409 and "Reject" in r.json()["detail"]
    assert order_of(order["id"]).status == "reupload_requested"


def test_customer_cannot_override_a_fail(client, db):
    order = processed(client, "preview")
    assert client.post(f"/api/admin/orders/{order['id']}/approve", json={"note": "x"}).status_code == 403
    assert client.post(f"/api/orders/{order['id']}/checkout", json={}).status_code == 409


def test_engine_fail_queues_retake_email(client, db, emails_dir):
    order = processed(client, "preview")
    assert "retake_needed" in templates(order["id"])
    send_emails()
    assert list(emails_dir.glob("*retake_needed*.txt"))


def test_refund_withdraws_files(client, admin, db):
    order = processed(client, "final")
    co = checkout(client, order["id"])
    webhook(client, session_of(co["redirect_url"]))
    final_url = client.get(f"/api/orders/{order['id']}/files").json()["finals"][0]["url"]
    assert admin.post(f"/api/admin/orders/{order['id']}/refund", json={"note": "duplicate order"}).status_code == 200
    assert order_of(order["id"]).status == "refunded"
    assert client.get(final_url).status_code == 403
    assert client.get(f"/api/orders/{order['id']}/files").json()["finals"] == []
