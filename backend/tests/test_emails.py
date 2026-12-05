"""Part 11: templates, DevProvider files, the email queue with retries, email verification."""
from sqlalchemy import select

from conftest import create_order, jpeg_bytes, pay, process, register, send_emails, upload
from test_jobs import fake_compute

from app.config import get_settings
from app.database import SessionLocal
from app.emails import EmailSendError, render, set_email_provider
from app.models import EmailLog, Job, Order
from app.security import create_email_token


def logs() -> list[EmailLog]:
    with SessionLocal() as s:
        return list(s.scalars(select(EmailLog).order_by(EmailLog.id)))


def test_dev_provider_writes_html_and_text(client, db, emails_dir):
    create_order(client)
    assert send_emails() == 1
    html = list(emails_dir.glob("*order_received*.html"))
    txt = list(emails_dir.glob("*order_received*.txt"))
    assert len(html) == len(txt) == 1
    page = html[0].read_text(encoding="utf-8")
    assert page.lstrip().startswith("<!-- To: guest@example.com") and "<!DOCTYPE html>" in page
    assert "AED 35.00" in page and "We received your order" in page
    assert "Subject: We received your order #" in txt[0].read_text(encoding="utf-8")
    (log,) = logs()
    assert (log.status, log.template, log.to_email) == ("sent", "order_received", "guest@example.com")
    assert log.provider_id.startswith("dev-") and log.sent_at is not None


def test_full_order_sends_receipt_and_download_link(client, db, emails_dir):
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("final"))
    pay(client, order["id"])
    send_emails()
    assert [l.template for l in logs()] == ["order_received", "download_ready", "payment_receipt"]
    assert all(l.status == "sent" for l in logs())
    # the link in the email opens a page of fresh short-lived file links
    page = next(emails_dir.glob("*download_ready*.txt")).read_text(encoding="utf-8")
    link = next(w for w in page.split() if "/download?" in w)
    path = link.replace(get_settings().public_api_url, "")
    r = client.get(path)
    assert r.status_code == 200 and "/api/files/" in r.text
    assert client.get(path.replace("sig=", "sig=0")).status_code == 403


def test_values_are_html_escaped():
    _, html, text = render("retake_needed", {"order_ref": "AB", "document_name": "<b>X</b>",
                                             "order_url": "https://x", "messages": ["a <script>"],
                                             "note": "<i>n</i>"})
    assert "<b>X</b>" not in html and "&lt;b&gt;X&lt;/b&gt;" in html
    assert "<script>" not in html and "&lt;i&gt;n&lt;/i&gt;" in html
    assert "a <script>" in text  # plain text needs no escaping


class Flaky:
    name = "flaky"

    def __init__(self, fail_times: int):
        self.fail_times, self.sent = fail_times, []

    def send(self, to, subject, html, text, tag):
        if self.fail_times:
            self.fail_times -= 1
            raise EmailSendError("smtp down")
        self.sent.append(to)
        return "ok-1"


def test_failed_send_is_retried(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "job_retry_backoff_s", [0])
    flaky = Flaky(fail_times=1)
    set_email_provider(flaky)
    create_order(client)
    send_emails()  # attempt 1 fails, attempt 2 (no backoff) succeeds
    assert flaky.sent == ["guest@example.com"]
    (log,) = logs()
    assert log.status == "sent" and log.error is None


def test_email_marked_failed_after_last_attempt(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "job_retry_backoff_s", [0])
    set_email_provider(Flaky(fail_times=99))
    create_order(client)
    send_emails()
    (log,) = logs()
    assert log.status == "failed" and "smtp down" in log.error
    with SessionLocal() as s:
        job = s.scalar(select(Job).where(Job.job_type == "send_email"))
        assert job.status == "failed" and job.attempts == get_settings().job_max_attempts


def test_register_sends_verification(client, db, emails_dir):
    register(client, "new@example.com")
    assert client.get("/api/auth/me").json()["email_verified"] is False
    send_emails()
    assert list(emails_dir.glob("*verify_email*.html"))
    assert [l.template for l in logs()] == ["verify_email"]


def test_verification_links_earlier_guest_orders(make_client, db):
    guest = make_client()
    o1 = create_order(guest, email="Mixed@Example.com")
    o2 = create_order(make_client(), email="mixed@example.com")
    other = create_order(make_client(), email="someone.else@example.com")
    user_client = make_client()
    user = register(user_client, "mixed@example.com")
    assert user_client.get("/api/orders").json() == []  # not linked by registering alone

    token = create_email_token(user["id"], "mixed@example.com")
    r = user_client.post("/api/auth/verify-email", json={"token": token})
    assert r.status_code == 200 and r.json() == {"email_verified": True, "linked_orders": 2}
    ids = {o["id"] for o in user_client.get("/api/orders").json()}
    assert ids == {o1["id"], o2["id"]}
    with SessionLocal() as s:
        assert str(s.get(Order, other["id"]).user_id) != user["id"]
    assert user_client.get("/api/auth/me").json()["email_verified"] is True


def test_bad_verification_tokens(client, db):
    user = register(client, "v@example.com")
    for token in ("junk", create_email_token(user["id"], "someone@else.com")):
        assert client.post("/api/auth/verify-email", json={"token": token}).status_code == 400
    # a session token is not a verification token, and vice versa
    session_token = client.cookies.get(get_settings().session_cookie_name)
    assert client.post("/api/auth/verify-email", json={"token": session_token}).status_code == 400
    from app.security import decode_token
    assert decode_token(create_email_token(user["id"], "v@example.com")) is None


def test_resend_verification(client, db):
    register(client, "r@example.com")
    assert client.post("/api/auth/verify-email/resend").json() == {"status": "sent"}
    assert [l.template for l in logs()] == ["verify_email", "verify_email"]
