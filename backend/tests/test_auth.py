"""Accounts, session cookie, guest checkout, and who can read which order."""
from conftest import create_order, register

from app.database import SessionLocal
from app.models import User
from app.security import hash_password


def test_register_sets_a_safe_session_cookie(client):
    r = client.post("/api/auth/register", json={"name": "Asha", "email": " Asha@Example.com ",
                                                "mobile": "+971501234567", "password": "longenough1"})
    assert r.status_code == 201, r.text
    assert r.json()["email"] == "asha@example.com"  # normalised
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith("session=")
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    me = client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["is_guest"] is False


def test_register_rejects_duplicate_email_and_short_password(client, make_client):
    register(client, "dup@example.com")
    r = make_client().post("/api/auth/register", json={"name": "X", "email": "DUP@example.com",
                                                       "mobile": "1", "password": "longenough1"})
    assert r.status_code == 409
    r = make_client().post("/api/auth/register", json={"name": "X", "email": "new@example.com",
                                                       "mobile": "1", "password": "short"})
    assert r.status_code == 422


def test_login_logout(make_client):
    register(make_client(), "lee@example.com", "the password 1")
    c = make_client()
    assert c.get("/api/auth/me").status_code == 401
    assert c.post("/api/auth/login", json={"email": "lee@example.com", "password": "wrong pass"}).status_code == 401
    # unknown email: same status and message as a wrong password
    bad = c.post("/api/auth/login", json={"email": "nobody@example.com", "password": "x"})
    assert bad.status_code == 401 and bad.json()["detail"] == "Wrong email or password."
    assert c.post("/api/auth/login", json={"email": "LEE@example.com", "password": "the password 1"}).status_code == 200
    assert c.get("/api/auth/me").json()["email"] == "lee@example.com"
    assert c.post("/api/auth/logout").status_code == 204
    assert c.get("/api/auth/me").status_code == 401


def test_logout_revokes_the_token_on_every_device(make_client):
    register(make_client(), "rev@example.com", "the password 1")
    phone, laptop = make_client(), make_client()
    for c in (phone, laptop):
        assert c.post("/api/auth/login", json={"email": "rev@example.com", "password": "the password 1"}).status_code == 200
    stolen = phone.cookies.get("session")               # a copy of the phone's cookie
    assert phone.post("/api/auth/logout").status_code == 204
    thief = make_client()
    thief.cookies.set("session", stolen)
    assert thief.get("/api/auth/me").status_code == 401, "the logged-out token is refused"
    assert laptop.get("/api/auth/me").status_code == 401, "logout signs out everywhere"
    # Logging in again works, with a fresh token.
    assert laptop.post("/api/auth/login", json={"email": "rev@example.com", "password": "the password 1"}).status_code == 200
    assert laptop.get("/api/auth/me").status_code == 200


def test_logout_without_a_session_is_fine(make_client):
    assert make_client().post("/api/auth/logout").status_code == 204


def test_token_without_version_counts_as_version_zero(client):
    """Tokens issued before token_version existed keep working until the user logs out."""
    import jwt as pyjwt

    from app.config import get_settings
    register(client, "old@example.com")
    claims = pyjwt.decode(client.cookies.get("session"), options={"verify_signature": False})
    claims.pop("tv")
    old = pyjwt.encode(claims, get_settings().jwt_secret, algorithm="HS256")
    client.cookies.clear()
    client.cookies.set("session", old)
    assert client.get("/api/auth/me").status_code == 200


def test_tampered_cookie_is_ignored(client):
    register(client, "t@example.com")
    token = client.cookies.get("session")
    head, payload, signature = token.split(".")
    # Change the signature (or forge another user's payload): both must be refused.
    client.cookies.clear()
    client.cookies.set("session", f"{head}.{payload}.{signature[::-1]}")
    assert client.get("/api/auth/me").status_code == 401
    client.cookies.clear()
    client.cookies.set("session", "not-a-jwt")
    assert client.get("/api/auth/me").status_code == 401


def test_guest_checkout_with_only_an_email(client):
    order = create_order(client, email="Guest@Example.com")
    assert order["status"] == "draft"
    me = client.get("/api/auth/me").json()
    assert me["is_guest"] is True and me["email"] == "guest@example.com"
    assert client.get(f"/api/orders/{order['id']}").status_code == 200
    # order history needs an account
    assert client.get("/api/orders").status_code == 403


def test_guest_needs_an_email(client):
    from conftest import a_document

    code, slug = a_document()
    r = client.post("/api/orders", json={"country_code": code, "document_slug": slug})
    assert r.status_code == 422


def test_order_validation(client):
    from conftest import a_document

    code, slug = a_document()
    bad_country = client.post("/api/orders", json={"country_code": "ZZ", "document_slug": slug, "email": "a@b.co"})
    assert bad_country.status_code == 422
    bad_decl = client.post("/api/orders", json={"country_code": code, "document_slug": slug, "email": "a@b.co",
                                                "declarations": {"not_a_real_key": True}})
    assert bad_decl.status_code == 422
    ok = create_order(client, subject="infant", declarations={"religious_head_covering": True})
    assert ok["subject"] == "infant" and ok["declarations"]["religious_head_covering"] is True


def test_customer_cannot_read_another_customers_order(make_client):
    alice, bob = make_client(), make_client()
    register(alice, "alice@example.com")
    register(bob, "bob@example.com")
    order = create_order(alice, email=None)
    assert alice.get(f"/api/orders/{order['id']}").status_code == 200
    # 404, not 403: bob can't even tell the order exists
    assert bob.get(f"/api/orders/{order['id']}").status_code == 404
    assert bob.get(f"/api/orders/{order['id']}/files").status_code == 404
    assert [o["id"] for o in alice.get("/api/orders").json()] == [order["id"]]
    assert bob.get("/api/orders").json() == []
    # a guest can't read it either
    guest = make_client()
    create_order(guest)
    assert guest.get(f"/api/orders/{order['id']}").status_code == 404


def test_admin_can_read_every_order(make_client):
    alice = make_client()
    register(alice, "alice@example.com")
    order = create_order(alice, email=None)
    with SessionLocal() as s:
        s.add(User(name="Admin", email="admin@example.com", password_hash=hash_password("admin pass 1"),
                   role="admin"))
        s.commit()
    admin = make_client()
    assert admin.post("/api/auth/login", json={"email": "admin@example.com", "password": "admin pass 1"}).status_code == 200
    assert admin.get(f"/api/orders/{order['id']}").status_code == 200


def test_registering_does_not_take_over_guest_orders(make_client):
    guest = make_client()
    order = create_order(guest, email="same@example.com")
    attacker = make_client()
    register(attacker, "same@example.com")  # anyone can type someone else's email
    assert attacker.get(f"/api/orders/{order['id']}").status_code == 404
    assert attacker.get("/api/orders").json() == []
