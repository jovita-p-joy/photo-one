"""Part 10: checkout gate, signed + idempotent webhooks, amount check, transitions, mock pay page."""
import pytest
from sqlalchemy import func, select

from conftest import (checkout, create_order, jpeg_bytes, pay, process, register, session_of, upload,
                      webhook)
from test_jobs import fake_compute

from app.database import SessionLocal
from app.models import Order, Payment, RewardLedger, WebhookEvent
from app.payments import set_provider
from app.payments.ziina import ZiinaProvider


def order_with_photo(client, mode="final", **kw) -> dict:
    order = create_order(client, **kw)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute(mode))
    return order


def status(order_id) -> str:
    with SessionLocal() as s:
        return s.get(Order, order_id).status


def count(model, **where) -> int:
    with SessionLocal() as s:
        return s.scalar(select(func.count()).select_from(model).filter_by(**where))


# ---- the photo gate ----

def test_fail_verdict_cannot_pay(client, db):
    order = order_with_photo(client, "preview")
    assert status(order["id"]) == "reupload_requested"
    r = client.post(f"/api/orders/{order['id']}/checkout", json={})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "photo_failed"
    assert detail["messages"][0]["message_for_user"] == "Hold the camera still."  # the customer's fix
    assert count(Payment) == 0


def test_no_photo_yet_cannot_pay(client, db):
    order = create_order(client)
    r = client.post(f"/api/orders/{order['id']}/checkout", json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_photo"


def test_warn_verdict_can_pay(client, db):
    order = order_with_photo(client, "warn")
    co = checkout(client, order["id"])
    assert co["redirect_url"].startswith("http") and "/mock-pay/mock_" in co["redirect_url"]
    assert status(order["id"]) == "pending_payment"


def test_only_the_owner_can_check_out(client, make_client, db):
    order = order_with_photo(client)
    other = make_client()
    create_order(other, email="other@example.com")
    assert other.post(f"/api/orders/{order['id']}/checkout", json={}).status_code == 404


# ---- webhooks ----

def test_pass_order_paid_by_webhook_and_released(client, db):
    order = order_with_photo(client)
    co = checkout(client, order["id"])
    assert status(order["id"]) == "pending_payment"
    assert client.get(f"/api/orders/{order['id']}/files").json()["finals"] == []  # not paid yet
    r = webhook(client, session_of(co["redirect_url"]))
    assert r.status_code == 200 and r.json() == {"result": "paid"}
    o = client.get(f"/api/orders/{order['id']}").json()
    assert o["status"] == "paid" and o["released"] is True and o["paid_at"]
    files = client.get(f"/api/orders/{order['id']}/files").json()
    assert files["paid"] is True and len(files["finals"]) == 1
    with SessionLocal() as s:
        assert s.scalar(select(Payment.status)) == "completed"


def test_duplicate_webhook_is_ignored(client, db):
    register(client, "buyer@example.com")  # an account, so points are earned too
    order = order_with_photo(client, email=None)
    co = checkout(client, order["id"])
    sid = session_of(co["redirect_url"])
    first = webhook(client, sid, event_id="evt_same")
    again = webhook(client, sid, event_id="evt_same")
    assert first.json() == {"result": "paid"}
    assert again.status_code == 200 and again.json() == {"result": "duplicate"}
    assert count(WebhookEvent) == 1
    # points earned once, receipt queued once
    assert count(RewardLedger, reason="earned_on_payment") == 1


def test_wrong_amount_is_rejected(client, db):
    order = order_with_photo(client)
    co = checkout(client, order["id"])
    sid = session_of(co["redirect_url"])
    r = webhook(client, sid, amount_minor=100)  # 1.00 AED instead of the price
    assert r.status_code == 400 and "amount" in r.json()["detail"]
    assert status(order["id"]) == "pending_payment"
    with SessionLocal() as s:
        assert s.scalar(select(Payment.status)) == "pending"
        assert s.scalar(select(WebhookEvent.processed)) is False  # kept for inspection, not applied


def test_wrong_currency_is_rejected(client, db):
    order = order_with_photo(client)
    sid = session_of(checkout(client, order["id"])["redirect_url"])
    assert webhook(client, sid, currency="USD").status_code == 400
    assert status(order["id"]) == "pending_payment"


def test_bad_signature_is_rejected(client, db):
    from app.payments.mock import MockProvider

    order = order_with_photo(client)
    sid = session_of(checkout(client, order["id"])["redirect_url"])
    body, headers = MockProvider.build_webhook(sid, "completed", 3500)
    headers["x-mock-signature"] = "0" * 64
    r = client.post("/api/payments/webhook/mock", content=body, headers=headers)
    assert r.status_code == 400
    # a body changed after signing is refused too
    body2, headers2 = MockProvider.build_webhook(sid, "completed", 3500)
    r = client.post("/api/payments/webhook/mock", content=body2.replace(b"3500", b"3600"), headers=headers2)
    assert r.status_code == 400
    assert status(order["id"]) == "pending_payment" and count(WebhookEvent) == 0


def test_failed_payment_then_retry(client, db):
    order = order_with_photo(client)
    sid = session_of(checkout(client, order["id"])["redirect_url"])
    assert webhook(client, sid, outcome="failed").json() == {"result": "payment_failed"}
    assert status(order["id"]) == "payment_failed"
    pay(client, order["id"])  # a new checkout works after a failure
    assert status(order["id"]) == "paid"


def test_invalid_transitions_are_ignored(client, db):
    order = order_with_photo(client)
    sid = session_of(checkout(client, order["id"])["redirect_url"])
    assert webhook(client, sid).json() == {"result": "paid"}
    # a late "failed" (other event id) for the same payment must not undo the payment
    assert webhook(client, sid, outcome="failed").json() == {"result": "ignored"}
    assert status(order["id"]) == "paid"


def test_webhook_of_a_replaced_checkout_is_ignored(client, db):
    order = order_with_photo(client)
    old = session_of(checkout(client, order["id"])["redirect_url"])
    new = session_of(checkout(client, order["id"])["redirect_url"])  # customer clicked "pay" again
    assert webhook(client, old).json() == {"result": "ignored"}
    assert status(order["id"]) == "pending_payment"
    assert webhook(client, new).json() == {"result": "paid"}


def test_unknown_provider_webhook(client, db):
    assert client.post("/api/payments/webhook/ziina", content=b"{}").status_code == 404


# ---- mock pay page ----

def test_mock_pay_page_pay_button(client, make_client, db):
    order = order_with_photo(client)
    co = checkout(client, order["id"])
    sid = session_of(co["redirect_url"])
    browser = make_client()  # the provider's page needs no session
    page = browser.get(f"/mock-pay/{sid}")
    assert page.status_code == 200 and "Pay AED 35.00" in page.text and "Fail" in page.text
    done = browser.post(f"/mock-pay/{sid}", data={"outcome": "completed"})
    assert done.status_code == 200 and "paid" in done.text
    assert status(order["id"]) == "paid"


def test_mock_pay_page_fail_button(client, db):
    order = order_with_photo(client)
    sid = session_of(checkout(client, order["id"])["redirect_url"])
    client.post(f"/mock-pay/{sid}", data={"outcome": "failed"})
    assert status(order["id"]) == "payment_failed"


def test_mock_pay_page_absent_with_a_real_provider(client, db):
    set_provider(ZiinaProvider())
    assert client.get("/mock-pay/mock_x").status_code == 404


def test_ziina_stub_refuses_checkout(client, db):
    order = order_with_photo(client)
    set_provider(ZiinaProvider())
    r = client.post(f"/api/orders/{order['id']}/checkout", json={})
    assert r.status_code == 503 and "Ziina" in r.json()["detail"]["message"]
    assert status(order["id"]) == "ready_for_payment"


@pytest.mark.parametrize("slug_price", [("45.50", "4550")])
def test_price_comes_from_settings(client, admin, db, slug_price):
    from conftest import a_document

    price, minor = slug_price
    slug = a_document()[1]
    r = admin.put("/api/admin/settings/prices", json={"value": {"default": "35", "by_document": {slug: price}}})
    assert r.status_code == 200, r.text
    order = order_with_photo(client)
    assert order["price_aed"] == price
    assert client.get(f"/api/documents/{slug}").json()["price_aed"] == price
    co = checkout(client, order["id"])
    assert co["amount_due_aed"] == price
    assert webhook(client, session_of(co["redirect_url"]), amount_minor=int(minor)).json() == {"result": "paid"}
