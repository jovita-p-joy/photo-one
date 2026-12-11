"""Part 15: final files re-made with FINAL_BG_MODEL after payment (render_final job), with the
preview-model files as the fallback whenever that model fails. The engine is faked."""
import pytest
from sqlalchemy import select

from conftest import create_order, jpeg_bytes, pay, process, send_emails, upload
from test_jobs import fake_compute

from app.config import get_settings
from app.database import SessionLocal
from app.models import EmailLog, Job, Order, Photo
from app.services.processing import FinalOutput, OutFile
from app.worker import InlineExecutor, JobTimeout, recover_stuck_finals, run_once

FINAL = ("render_final",)
MODEL = "fake-final-model"


@pytest.fixture
def final_render(db, monkeypatch):
    """Final render on (conftest switches it off for every other test)."""
    monkeypatch.setattr(get_settings(), "final_bg_model", MODEL)


def fake_final(deliverable=True, seen=None):
    """Stands in for processing.compute_final: one processed file, 400 x 500."""
    def compute_final(data, rule, subject, force_final, model, keep_loaded=False, studio=None):
        if seen is not None:
            seen.update(model=model, force_final=force_final, keep_loaded=keep_loaded)
        files = [OutFile("processed", "print", "jpg", jpeg_bytes(400, 500), 400, 500)] if deliverable else []
        return FinalOutput(deliverable, "final" if deliverable else "preview",
                           "pass" if deliverable else "fail", model, files, 1.5)
    return compute_final


def exploding_final(exc):
    def compute_final(*args):
        raise exc
    return compute_final


def run_final(compute_final) -> None:
    assert run_once(InlineExecutor(), job_types=FINAL, compute_final=compute_final) is True


def paid_order(client) -> dict:
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("final"))
    pay(client, order["id"])
    return order


def state(order_id):
    with SessionLocal() as s:
        o = s.get(Order, order_id)
        live = [(p.kind, p.width_px) for p in s.scalars(select(Photo).where(
            Photo.order_id == o.id, Photo.kind == "processed", Photo.deleted_at.is_(None)))]
        job = s.scalar(select(Job).where(Job.order_id == o.id, Job.job_type == "render_final"))
        emails = [e.template for e in s.scalars(select(EmailLog).where(EmailLog.order_id == o.id))]
        return o, live, job, emails


def test_payment_waits_for_the_final_render(client, final_render):
    order = paid_order(client)
    o, live, job, emails = state(order["id"])
    assert o.status == "paid" and o.released_at is None          # paid, not released yet
    assert job is not None and job.status == "queued"
    assert "download_ready" not in emails
    files = client.get(f"/api/orders/{order['id']}/files").json()
    assert files["paid"] is False and files["finals"] == []      # nothing to download yet
    assert client.get(f"/api/orders/{order['id']}").json()["released"] is False


def test_final_render_replaces_files_and_releases(client, final_render):
    order = paid_order(client)
    seen = {}
    run_final(fake_final(seen=seen))
    o, live, job, emails = state(order["id"])
    assert seen == {"model": MODEL, "force_final": False, "keep_loaded": False}
    assert o.released_at is not None and "download_ready" in emails
    assert live == [("processed", 400)]                          # the new file only, old one retired
    assert job.status == "done" and job.result["final_model"] == MODEL
    assert job.result["fallback_reason"] is None
    finals = client.get(f"/api/orders/{order['id']}/files").json()["finals"]
    assert [f["width_px"] for f in finals] == [400]
    assert send_emails() >= 1


@pytest.mark.parametrize("compute_final, why", [
    (exploding_final(RuntimeError("bad allocation")), "RuntimeError: bad allocation"),
    (exploding_final(MemoryError()), "MemoryError"),
    (exploding_final(JobTimeout("timed out after 600s")), "JobTimeout"),
    (fake_final(deliverable=False), "not deliverable"),
])
def test_final_model_failure_falls_back_to_preview_files(client, final_render, compute_final, why):
    order = paid_order(client)
    run_final(compute_final)
    o, live, job, emails = state(order["id"])
    assert o.released_at is not None and "download_ready" in emails   # the customer still gets files
    assert live == [("processed", 480)]                               # the preview-model file
    assert job.status == "done" and why in job.result["fallback_reason"]
    assert job.result["final_model"] == "isnet-general-use"


def test_refund_during_render_releases_nothing(client, admin, final_render):
    order = paid_order(client)
    assert admin.post(f"/api/admin/orders/{order['id']}/refund", json={"note": "changed mind"}).status_code == 200
    run_final(fake_final())
    o, live, job, emails = state(order["id"])
    assert o.status == "refunded" and o.released_at is None
    assert "download_ready" not in emails
    assert job.status == "done" and "skipped" in job.result


def test_admin_approval_of_warn_queues_render(client, admin, final_render):
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    process(fake_compute("warn"))
    pay(client, order["id"])
    assert state(order["id"])[0].status == "needs_review"
    r = admin.post(f"/api/admin/orders/{order['id']}/approve", json={"note": "ok"})
    assert r.status_code == 200 and r.json()["result"] == "preparing"
    run_final(fake_final())
    assert state(order["id"])[0].released_at is not None


def test_render_job_does_not_hide_the_check_report(client, final_render):
    """The photo's status endpoint and the order's report stay those of the check job."""
    order = create_order(client)
    photo_id = upload(client, order["id"], jpeg_bytes()).json()["photo_id"]
    process(fake_compute("final"))
    pay(client, order["id"])
    run_final(fake_final())
    report = client.get(f"/api/photos/{photo_id}").json()["report"]
    assert report["verdict"] == "pass" and "checks" in report


def test_off_by_default_releases_at_payment(client, db):
    order = paid_order(client)
    o, live, job, emails = state(order["id"])
    assert o.released_at is not None and job is None


# ---- worker start-up recovery (recover_stuck_finals) -------------------------------------


def make_stuck(order_id, job_status):
    """Paid order whose render_final job is gone (None) or ended with this status, while the
    order was never released: what a crash or a full disk mid-release leaves behind."""
    with SessionLocal() as s:
        job = s.scalar(select(Job).where(Job.order_id == order_id, Job.job_type == "render_final"))
        if job_status is None:
            s.delete(job)
        else:
            job.status = job_status
        s.commit()


def test_recovery_requeues_when_the_job_is_missing(client, final_render):
    order = paid_order(client)
    make_stuck(order["id"], None)
    assert [a for _, a in recover_stuck_finals()] == ["requeued"]
    o, live, job, emails = state(order["id"])
    assert o.released_at is None and job.status == "queued"
    run_final(fake_final())                                  # ...and the new job finishes it
    assert state(order["id"])[0].released_at is not None


def test_recovery_releases_after_a_failed_final(client, final_render):
    """Already failed once: don't run the slow model again, hand out the preview-model files."""
    order = paid_order(client)
    make_stuck(order["id"], "failed")
    assert [a for _, a in recover_stuck_finals()] == ["released"]
    o, live, job, emails = state(order["id"])
    assert o.released_at is not None and "download_ready" in emails
    assert live == [("processed", 480)]


def test_recovery_releases_when_final_render_is_now_off(client, final_render, monkeypatch):
    order = paid_order(client)
    make_stuck(order["id"], None)
    monkeypatch.setattr(get_settings(), "final_bg_model", "")
    assert [a for _, a in recover_stuck_finals()] == ["released"]
    assert state(order["id"])[0].released_at is not None


@pytest.mark.parametrize("job_status", ["queued", "processing"])
def test_recovery_leaves_a_job_on_its_way_alone(client, final_render, job_status):
    order = paid_order(client)
    make_stuck(order["id"], job_status)
    assert recover_stuck_finals() == []
    o, _, job, _ = state(order["id"])
    assert o.released_at is None and job.status == job_status


def test_recovery_ignores_released_and_refunded_orders(client, admin, final_render):
    released = paid_order(client)
    run_final(fake_final())
    refunded = paid_order(client)
    assert admin.post(f"/api/admin/orders/{refunded['id']}/refund", json={"note": "x"}).status_code == 200
    make_stuck(refunded["id"], None)
    assert recover_stuck_finals() == []
    assert state(released["id"])[0].released_at is not None
    assert state(refunded["id"])[0].status == "refunded"
