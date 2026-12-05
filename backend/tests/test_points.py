"""Part 10: reward points (registered users only): earn on payment, redeem at checkout, refund."""
from decimal import Decimal

from conftest import checkout, create_order, jpeg_bytes, pay, process, register, session_of, upload, webhook
from test_jobs import fake_compute

from app.database import SessionLocal
from app.models import RewardLedger, User
from app.services import points
from app.services.settings_store import RewardRules

RULES = RewardRules(earn_per_aed=Decimal("1"), point_value_aed=Decimal("0.10"), max_redeem_pct=50)


def paid_order(client) -> dict:
    order = create_order(client, email=None)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("final"))
    pay(client, order["id"])
    return order


def give_points(client, n: int) -> None:
    uid = client.get("/api/auth/me").json()["id"]
    with SessionLocal() as s:
        s.add(RewardLedger(user_id=uid, order_id=None, delta=n, reason="admin_adjustment"))
        s.commit()


def ready_order(client) -> dict:
    order = create_order(client, email=None)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("final"))
    return order


def test_earn_on_payment(client, db):
    register(client, "p@example.com")
    order = paid_order(client)
    me = client.get("/api/me/points").json()
    assert me["balance"] == 35  # 35.00 AED paid x 1 point per AED
    assert me["point_value_aed"] == "0.10" and me["max_redeem_pct"] == 50  # for the pay page
    assert [(e["delta"], e["reason"], e["order_id"]) for e in me["history"]] == [(35, "earned_on_payment", order["id"])]


def test_nothing_earned_before_payment_succeeds(client, db):
    register(client, "p@example.com")
    order = ready_order(client)
    sid = session_of(checkout(client, order["id"])["redirect_url"])
    webhook(client, sid, outcome="failed")
    assert client.get("/api/me/points").json()["balance"] == 0


def test_redeem_at_checkout(client, db):
    register(client, "p@example.com")
    give_points(client, 100)
    order = ready_order(client)
    co = checkout(client, order["id"], points=100)
    assert co["points_redeemed"] == 100 and co["amount_due_aed"] == "25.00"  # 35 - 100 x 0.10
    # held, not yet deducted
    assert client.get("/api/me/points").json()["balance"] == 100
    assert webhook(client, session_of(co["redirect_url"])).json() == {"result": "paid"}
    me = client.get("/api/me/points").json()
    # -100 redeemed, +25 earned on the 25 AED actually paid
    assert me["balance"] == 100 - 100 + 25
    assert {(e["delta"], e["reason"]) for e in me["history"]} >= {(-100, "redeemed"), (25, "earned_on_payment")}


def test_redeem_is_capped_at_max_share(client, db):
    register(client, "p@example.com")
    give_points(client, 1000)
    order = ready_order(client)
    r = client.post(f"/api/orders/{order['id']}/checkout", json={"points": 176})  # > 50% of 35 AED
    assert r.status_code == 422
    assert r.json()["detail"]["max_points"] == 175
    assert checkout(client, order["id"], points=175)["amount_due_aed"] == "17.50"


def test_redeem_more_than_balance_refused(client, db):
    register(client, "p@example.com")
    give_points(client, 20)
    order = ready_order(client)
    r = client.post(f"/api/orders/{order['id']}/checkout", json={"points": 21})
    assert r.status_code == 422 and r.json()["detail"]["max_points"] == 20


def test_held_points_cannot_be_spent_twice(client, db):
    register(client, "p@example.com")
    give_points(client, 100)
    first, second = ready_order(client), ready_order(client)
    checkout(client, first["id"], points=100)  # pending: the 100 points are held
    r = client.post(f"/api/orders/{second['id']}/checkout", json={"points": 1})
    assert r.status_code == 422 and r.json()["detail"]["max_points"] == 0


def test_failed_payment_releases_held_points(client, db):
    register(client, "p@example.com")
    give_points(client, 100)
    first, second = ready_order(client), ready_order(client)
    sid = session_of(checkout(client, first["id"], points=100)["redirect_url"])
    webhook(client, sid, outcome="failed")
    assert checkout(client, second["id"], points=100)["points_redeemed"] == 100


def test_guest_cannot_redeem_and_earns_nothing(client, db):
    order = create_order(client)  # guest
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("final"))
    r = client.post(f"/api/orders/{order['id']}/checkout", json={"points": 10})
    assert r.status_code == 403
    pay(client, order["id"])
    with SessionLocal() as s:
        assert s.query(RewardLedger).count() == 0
    assert client.get("/api/me/points").status_code == 403  # guests have no points page


def test_refund_reverses_points(client, admin, db):
    register(client, "p@example.com")
    give_points(client, 100)
    order = ready_order(client)
    pay(client, order["id"], points=50)  # -50 redeemed, +30 earned on 30 AED
    assert client.get("/api/me/points").json()["balance"] == 100 - 50 + 30
    r = admin.post(f"/api/admin/orders/{order['id']}/refund", json={"note": "customer asked"})
    assert r.status_code == 200, r.text
    me = client.get("/api/me/points").json()
    assert me["balance"] == 100  # back to where it was
    assert {(e["delta"], e["reason"]) for e in me["history"]} >= {(-30, "refund_reversal"), (50, "refund_return")}
    # a second refund is refused (and could not double-reverse anyway: unique per order+reason)
    assert admin.post(f"/api/admin/orders/{order['id']}/refund", json={}).status_code == 409


def test_unit_maths():
    assert points.max_redeemable(Decimal("35.00"), RULES) == 175
    assert points.amount_due(Decimal("35.00"), 175, RULES) == Decimal("17.50")
    assert points.earned_for(Decimal("17.50"), RULES) == 17  # rounded down
