"""Part 12: admin-only access, orders list/detail, rule editing with versions, settings, audit."""
import pytest
from sqlalchemy import delete, select

from conftest import a_document, create_order, jpeg_bytes, pay, process, register, upload
from test_jobs import fake_compute

from app.database import SessionLocal
from app.models import AuditLog, DocumentRule, DocumentRuleVersion
from app.routers.admin import router as admin_router
from engine import rules
from engine.rules import Document

# Every route of the admin router (paths include the /api/admin prefix).
ADMIN_ROUTES = sorted({(m, r.path) for r in admin_router.routes for m in r.methods})


def _url(path: str) -> str:
    # any value for path parameters: the role check runs before anything is looked up
    return (path.replace("{order_id}", "00000000-0000-0000-0000-000000000000")
                .replace("{photo_id}", "00000000-0000-0000-0000-000000000000")
                .replace("{slug}", "ae-visa").replace("{key}", "prices"))


@pytest.mark.parametrize("method,path", ADMIN_ROUTES)
def test_customers_and_guests_cannot_call_admin_endpoints(make_client, db, method, path):
    anonymous = make_client()
    guest = make_client()
    create_order(guest)
    customer = make_client()
    register(customer, "c@example.com")
    assert anonymous.request(method, _url(path), json={}).status_code == 401
    assert guest.request(method, _url(path), json={}).status_code == 403
    assert customer.request(method, _url(path), json={}).status_code == 403


def test_there_are_admin_routes():
    assert len(ADMIN_ROUTES) >= 12


# ---- orders ----

def test_orders_list_filters_and_detail(client, admin, db):
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("final"))
    pay(client, order["id"])
    create_order(client)  # a second, draft order

    all_ = admin.get("/api/admin/orders").json()
    assert all_["total"] == 2
    paid = admin.get("/api/admin/orders", params={"status": "paid"}).json()
    assert [i["id"] for i in paid["items"]] == [order["id"]]
    assert admin.get("/api/admin/orders", params={"document": "no-such-doc"}).json()["total"] == 0
    assert admin.get("/api/admin/orders", params={"document": a_document()[1]}).json()["total"] == 2
    assert admin.get("/api/admin/orders", params={"date_from": "2000-01-01", "date_to": "2000-01-02"}).json()["total"] == 0

    d = admin.get(f"/api/admin/orders/{order['id']}").json()
    assert d["order"]["status"] == "paid" and d["order"]["customer_email"] == "guest@example.com"
    assert d["checks"][0]["id"] == "sharpness" and "message_for_user" in d["checks"][0]
    assert {f["kind"] for f in d["files"]} >= {"original", "preview_watermarked", "processed"}
    assert d["payments"][0]["status"] == "completed"
    assert {e["template"] for e in d["emails"]} >= {"order_received", "payment_receipt", "download_ready"}
    # admin can open any file of the order (the original here) with the admin session
    original = next(f for f in d["files"] if f["kind"] == "original")
    r = admin.get(original["url"])
    assert r.status_code == 200 and r.content[:3] == b"\xff\xd8\xff"
    assert client.get(original["url"]).status_code == 403  # not with a customer session


def test_debug_image_is_admin_only(client, admin, db):
    """The real compute adds a 'debug' overlay; here one is stored by hand."""
    from app.models import Photo

    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("final"))
    with SessionLocal() as s:
        p = Photo(order_id=order["id"], kind="debug", output_id="checks", attempt=1, format="jpg",
                  storage_key=f"orders/{order['id']}/debug.jpg")
        s.add(p)
        s.commit()
    db.save(f"orders/{order['id']}/debug.jpg", jpeg_bytes(), "image/jpeg")
    d = admin.get(f"/api/admin/orders/{order['id']}").json()
    assert d["debug_image"] and admin.get(d["debug_image"]).status_code == 200
    # never through a customer signed link
    from app import signing
    exp, sig = signing.sign(p.id)
    assert client.get(f"/api/files/{p.id}?exp={exp}&sig={sig}").status_code == 403


# ---- document rules ----

@pytest.fixture
def restore_rule(db):
    """Put the rule row, its versions and the in-memory cache back after an edit test."""
    slug = a_document()[1]
    with SessionLocal() as s:
        row = s.scalar(select(DocumentRule).where(DocumentRule.slug == slug))
        saved = (row.rule, row.current_version, row.name, row.needs_confirmation)
    cached = rules.get_document(slug)
    yield slug
    with SessionLocal() as s:
        row = s.scalar(select(DocumentRule).where(DocumentRule.slug == slug))
        s.execute(delete(DocumentRuleVersion).where(DocumentRuleVersion.document_rule_id == row.id,
                                                    DocumentRuleVersion.version > saved[1]))
        row.rule, row.current_version, row.name, row.needs_confirmation = saved
        row.updated_by = None
        s.commit()
    rules.set_document(cached)


def test_rule_edit_creates_a_version_and_refreshes_the_cache(admin, restore_rule):
    slug = restore_rule
    before = admin.get(f"/api/admin/documents/{slug}").json()
    rule = before["rule"]
    rule["customer_tips"] = rule["customer_tips"] + ["Test tip from admin."]
    r = admin.put(f"/api/admin/documents/{slug}", json={"rule": rule, "change_note": "add a tip"})
    assert r.status_code == 200, r.text
    assert r.json() == {"slug": slug, "current_version": before["current_version"] + 1, "changed": ["customer_tips"]}

    after = admin.get(f"/api/admin/documents/{slug}").json()
    assert after["versions"][0]["version"] == before["current_version"] + 1
    assert after["versions"][0]["change_note"] == "add a tip"
    assert after["versions"][0]["changed_by"] is not None
    # the cache (public API) shows the new rule at once
    assert "Test tip from admin." in rules.get_document(slug).customer_tips
    assert "Test tip from admin." in admin.get(f"/api/documents/{slug}").json()["customer_tips"]
    # new orders use the new version
    o = create_order(admin)
    with SessionLocal() as s:
        from app.models import Order
        assert s.get(Order, o["id"]).rule_version == before["current_version"] + 1
        a = s.scalar(select(AuditLog).where(AuditLog.action == "document.edit"))
        assert a.target_id == slug and a.before["version"] + 1 == a.after["version"]
        assert "Test tip from admin." in a.after["changed"]["customer_tips"]


def test_rule_sync_keeps_an_admin_edit(admin, restore_rule):
    from app.services.rules_sync import refresh_cache, sync_rules

    slug = restore_rule
    rule = admin.get(f"/api/admin/documents/{slug}").json()["rule"]
    rule["recency_months"] = rule["recency_months"] + 1
    assert admin.put(f"/api/admin/documents/{slug}", json={"rule": rule, "change_note": "x" * 5}).status_code == 200
    rules.init_rules()  # a restart: the cache comes from the files again...
    with SessionLocal() as s:
        sync_rules(s)
        refresh_cache(s)  # ...then the database (admin) version wins
    assert rules.get_document(slug).recency_months == rule["recency_months"]


def test_invalid_rule_is_refused(admin, restore_rule):
    slug = restore_rule
    rule = admin.get(f"/api/admin/documents/{slug}").json()["rule"]
    version = admin.get(f"/api/admin/documents/{slug}").json()["current_version"]
    bad = dict(rule, recency_months=-3)
    r = admin.put(f"/api/admin/documents/{slug}", json={"rule": bad, "change_note": "bad edit"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["recency_months"]
    unknown = dict(rule, surprise_field=1)
    assert admin.put(f"/api/admin/documents/{slug}", json={"rule": unknown, "change_note": "bad edit"}).status_code == 422
    other_slug = dict(rule, slug="renamed")
    assert admin.put(f"/api/admin/documents/{slug}", json={"rule": other_slug, "change_note": "bad edit"}).status_code == 422
    assert admin.put(f"/api/admin/documents/{slug}", json={"rule": rule, "change_note": "no change"}).status_code == 400
    assert admin.get(f"/api/admin/documents/{slug}").json()["current_version"] == version
    Document.model_validate(rule)  # the cache was not touched with anything invalid


def test_documents_list(admin, db):
    docs = admin.get("/api/admin/documents").json()
    assert len(docs) == len([d for c in rules.get_countries() for d in c.documents])
    assert {"slug", "current_version", "price_aed", "needs_confirmation"} <= set(docs[0])


# ---- settings and audit ----

def test_settings_edit_is_validated_and_audited(admin, db):
    s = admin.get("/api/admin/settings").json()
    assert s["values"]["review_warn_before_release"] is True
    assert s["values"]["reward_rules"]["max_redeem_pct"] == 50

    new = {"earn_per_aed": "2", "point_value_aed": "0.05", "max_redeem_pct": 30}
    r = admin.put("/api/admin/settings/reward_rules", json={"value": new})
    assert r.status_code == 200
    assert admin.get("/api/admin/settings").json()["values"]["reward_rules"] == {
        "earn_per_aed": "2", "point_value_aed": "0.05", "max_redeem_pct": 30}

    assert admin.put("/api/admin/settings/reward_rules",
                     json={"value": new | {"max_redeem_pct": 150}}).status_code == 422
    assert admin.put("/api/admin/settings/prices", json={"value": {"default": "-1"}}).status_code == 422
    assert admin.put("/api/admin/settings/nope", json={"value": 1}).status_code == 404

    log = admin.get("/api/admin/audit", params={"target_type": "setting"}).json()
    assert len(log) == 1  # refused edits leave no audit row
    entry = log[0]
    assert entry["action"] == "setting.edit" and entry["target_id"] == "reward_rules"
    assert entry["admin_email"] == "admin@example.com"
    assert entry["before"]["max_redeem_pct"] == 50 and entry["after"]["max_redeem_pct"] == 30
    assert entry["created_at"]
