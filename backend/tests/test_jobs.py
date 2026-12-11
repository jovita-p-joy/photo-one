"""The Postgres job queue and the worker loop (run inline: no child process)."""
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from sqlalchemy import text

from conftest import PHOTO, create_order, jpeg_bytes, upload

from app.config import get_settings
from app.database import SessionLocal
from app.models import Job, Order, Photo, ValidationResult
from app.services import jobs
from app.services.processing import EngineOutput, OutFile
from app.services.watermark import make_preview
from app.worker import InlineExecutor, JobTimeout, PoolExecutor, run_once


def fake_compute(mode="final", seen=None):
    """Stands in for the engine: one 'print' output, a preview, a debug image and a report.
    mode: "final" (verdict pass), "warn" (final, verdict warn), "preview" (verdict fail, has
    outputs) or "none" (verdict fail, no outputs). Honours force_final like the real compute."""
    status = {"final": "final", "warn": "final", "preview": "preview", "none": "none"}[mode]
    level = {"final": "pass", "warn": "warn", "preview": "fail", "none": "fail"}[mode]

    def compute(data, rule, subject, wm_text, max_px, quality, force_final=False, studio=None):
        if seen is not None:
            seen["studio"] = studio
        rgb = np.full((1200, 960, 3), 200, np.uint8)
        files = []
        if status != "none":
            preview, w, h = make_preview(rgb, wm_text, max_px, quality)
            files.append(OutFile("preview_watermarked", "print", "jpg", preview, w, h))
        if status == "final" or (force_final and status == "preview"):
            files.append(OutFile("processed", "print", "jpg", jpeg_bytes(480, 600), 480, 600))
        check = {"id": "sharpness", "level": level, "passed": level != "fail",
                 "value": 31.5, "threshold": [15, 25], "message": "Hold the camera still."}
        msgs = [] if level == "pass" else [{"id": "sharpness", "level": level,
                                            "message_for_user": check["message"]}]
        report = {"status": status, "verdict": level, "document": rule["slug"],
                  "checks": [{**{k: check[k] for k in ("id", "passed", "level", "value", "threshold")},
                              "message_for_user": check["message"]}], "messages": msgs,
                  "guides": {"print": {"top_min": 0.06, "top_max": 0.16, "top": 0.1, "chin": 0.86}}}
        return EngineOutput(status, level, report, [check], files)
    return compute


def failing_compute(*args):
    raise RuntimeError("engine exploded")


def queue_jobs(n: int) -> list[uuid.UUID]:
    """n queued jobs on one order (no photo needed for claim tests)."""
    from conftest import a_document
    from app.models import DocumentRule, User
    from sqlalchemy import select

    with SessionLocal() as s:
        user = User(email="q@example.com", is_guest=True)
        s.add(user)
        s.flush()
        doc = s.scalar(select(DocumentRule).where(DocumentRule.slug == a_document()[1]))
        order = Order(user_id=user.id, document_rule_id=doc.id, rule_version=doc.current_version,
                      price_aed=0, amount_due_aed=0)
        s.add(order)
        s.flush()
        ids = []
        for i in range(n):
            j = jobs.enqueue(s, order.id, None)
            # distinct created_at so the order is deterministic
            j.created_at = datetime.now(timezone.utc) - timedelta(seconds=n - i)
            s.flush()
            ids.append(j.id)
        s.commit()
    return ids


def test_two_workers_never_take_the_same_job(db):
    first, second = queue_jobs(2)
    # Worker A claims inside a transaction it keeps open (row lock held)...
    a = SessionLocal()
    row_a = a.execute(jobs.CLAIM_SQL, {"lock_s": 60, "final_lock_s": 60}).first()
    assert row_a.id == first
    # ...worker B, at the same moment, skips the locked row instead of waiting or duplicating.
    with SessionLocal() as b:
        got_b = jobs.claim(b)
    assert got_b.id == second
    with SessionLocal() as c:
        assert jobs.claim(c) is None  # nothing left: A's job is locked, B's is processing
    a.commit()
    a.close()


def test_many_workers_in_parallel_get_each_job_once(db):
    ids = queue_jobs(30)
    taken: list[uuid.UUID] = []
    lock = threading.Lock()

    def worker():
        while True:
            with SessionLocal() as s:
                job = jobs.claim(s)
            if job is None:
                return
            with lock:
                taken.append(job.id)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(taken) == len(set(taken)) == 30
    assert set(taken) == set(ids)


def test_retry_then_fail_after_max_attempts(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "job_max_attempts", 3)
    monkeypatch.setattr(get_settings(), "job_retry_backoff_s", [0])
    order = create_order(client)
    photo_id = upload(client, order["id"], jpeg_bytes()).json()["photo_id"]

    for attempt in (1, 2):
        assert run_once(InlineExecutor(), failing_compute, PHOTO) is True
        with SessionLocal() as s:
            job = s.query(Job).filter_by(photo_id=photo_id).one()
            assert (job.status, job.attempts) == ("queued", attempt)  # back in the queue
            assert "engine exploded" in job.error
    assert run_once(InlineExecutor(), failing_compute, PHOTO) is True
    with SessionLocal() as s:
        job = s.query(Job).filter_by(photo_id=photo_id).one()
        assert (job.status, job.attempts) == ("failed", 3)
        assert "RuntimeError: engine exploded" in job.error and job.finished_at is not None
        assert s.get(Order, order["id"]).status == "draft"  # customer may upload again
    assert run_once(InlineExecutor(), failing_compute, PHOTO) is False  # failed jobs are not retried
    # the customer sees a friendly message, not the traceback
    status = client.get(f"/api/photos/{photo_id}").json()
    assert status["job"]["status"] == "failed"
    assert "Traceback" not in status["job"]["error"] and "upload it again" in status["job"]["error"]


def test_retry_waits_for_the_backoff(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "job_retry_backoff_s", [60])
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    assert run_once(InlineExecutor(), failing_compute, PHOTO) is True
    assert run_once(InlineExecutor(), failing_compute, PHOTO) is False  # not runnable for 60 s
    with SessionLocal() as s:
        job = s.query(Job).filter_by(job_type="process_photo").one()
        assert job.run_after > datetime.now(timezone.utc) + timedelta(seconds=50)


def test_stale_processing_job_is_reclaimed(db):
    (job_id,) = queue_jobs(1)
    with SessionLocal() as s:
        claimed = jobs.claim(s)
    # The worker "dies"; its lock expires.
    with SessionLocal() as s:
        s.execute(text("UPDATE jobs SET locked_until = now() - interval '1 second' WHERE id = :id"), {"id": job_id})
        s.commit()
    with SessionLocal() as s:
        again = jobs.claim(s)
    assert again.id == job_id and again.attempts == 2
    # The first worker comes back late: it no longer owns the job and cannot overwrite it.
    with SessionLocal() as s:
        assert jobs.mark_done(s, claimed, {"late": True}) is False
        s.rollback()
    with SessionLocal() as s:
        assert jobs.mark_done(s, again, {"ok": True}) is True
        s.commit()
        assert s.get(Job, job_id).status == "done"


def test_done_job_saves_outputs_report_and_checks(client, db):
    order = create_order(client)
    photo_id = upload(client, order["id"], jpeg_bytes()).json()["photo_id"]
    assert run_once(InlineExecutor(), fake_compute("final"), PHOTO) is True
    with SessionLocal() as s:
        job = s.query(Job).filter_by(job_type="process_photo").one()
        assert job.status == "done" and job.attempts == 1 and job.error is None
        kinds = sorted(p.kind for p in s.query(Photo).filter(Photo.kind != "original"))
        assert kinds == ["preview_watermarked", "processed"]
        vr = s.query(ValidationResult).one()
        assert (vr.check_id, vr.level, vr.value, vr.threshold) == ("sharpness", "pass", 31.5, [15, 25])
        assert str(vr.photo_id) == photo_id
        assert s.get(Order, order["id"]).status == "ready_for_payment"
    status = client.get(f"/api/photos/{photo_id}").json()
    assert status["job"]["status"] == "done"
    check = status["report"]["checks"][0]
    assert set(check) >= {"id", "passed", "value", "threshold", "message_for_user"}


def test_failed_photo_gets_no_final_files(client, db):
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    run_once(InlineExecutor(), fake_compute("preview"), PHOTO)
    with SessionLocal() as s:
        assert [p.kind for p in s.query(Photo).filter(Photo.kind != "original")] == ["preview_watermarked"]
        assert s.get(Order, order["id"]).status == "reupload_requested"


def test_pool_executor_kills_a_job_that_runs_too_long():
    ex = PoolExecutor(initializer=None)  # real child process, no models
    try:
        t0 = time.perf_counter()
        with pytest.raises(JobTimeout):
            ex.run(time.sleep, (30,), 1.0)
        assert time.perf_counter() - t0 < 15
        assert ex.run(abs, (-3,), 30) == 3  # a fresh child takes the next job
    finally:
        ex.close()


def test_job_carries_the_api_studio_mode_and_the_worker_follows_it(client, db, monkeypatch):
    """The API (camera guide) and the worker must agree on studio mode. The job is stamped
    with the API's mode when it is queued, and a worker with a different DEMO_STUDIO setting
    still makes the photo in the job's mode (it used to make square passport photos)."""
    from engine import config as engine_config

    monkeypatch.setattr(get_settings(), "demo_studio", True)       # the API: studio
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    with SessionLocal() as s:
        job = s.query(Job).filter_by(job_type="process_photo").one()
        assert job.payload["studio"] == engine_config.STUDIO_LOOK
    monkeypatch.setattr(get_settings(), "demo_studio", False)      # the worker: not studio
    seen: dict = {}
    assert run_once(InlineExecutor(), fake_compute("final", seen), PHOTO) is True
    assert seen["studio"] == engine_config.STUDIO_LOOK


def test_job_queued_outside_studio_mode_stays_a_document_photo(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "demo_studio", False)
    order = create_order(client)
    upload(client, order["id"], jpeg_bytes())
    monkeypatch.setattr(get_settings(), "demo_studio", True)       # worker in studio mode
    seen: dict = {}
    run_once(InlineExecutor(), fake_compute("final", seen), PHOTO)
    assert seen["studio"] is None


def test_render_final_inherits_the_studio_mode_of_its_photo(client, db, monkeypatch):
    from engine import config as engine_config

    monkeypatch.setattr(get_settings(), "demo_studio", True)
    order = create_order(client)
    photo_id = upload(client, order["id"], jpeg_bytes()).json()["photo_id"]
    monkeypatch.setattr(get_settings(), "demo_studio", False)      # mode changed since
    with SessionLocal() as s:
        final = jobs.enqueue(s, uuid.UUID(order["id"]), uuid.UUID(photo_id), job_type="render_final")
        assert final.payload["studio"] == engine_config.STUDIO_LOOK
        s.rollback()


def test_old_job_without_a_stamp_uses_the_worker_setting(db, monkeypatch):
    from engine import config as engine_config
    from app.worker import _studio

    claimed = jobs.ClaimedJob(uuid.uuid4(), None, None, "process_photo", 1, payload={"force_final": False})
    monkeypatch.setattr(get_settings(), "demo_studio", True)
    assert _studio(claimed) == engine_config.STUDIO_LOOK
    monkeypatch.setattr(get_settings(), "demo_studio", False)
    assert _studio(claimed) is None
