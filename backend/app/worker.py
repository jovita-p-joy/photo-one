"""Background worker: python -m app.worker   (run from backend\\, next to the API)

Loop: claim a job from the jobs table -> run the engine -> save files, checks and report.

Why a child process: a job must be stoppable after job_timeout_s, and a Python thread cannot
be killed (on Windows or anywhere). So the engine runs in ONE long-lived child process
(multiprocessing.Pool with a single process). Its initializer loads the face model and the
background model once; every job reuses them. If a job runs too long, the child is
terminated and a fresh one started (models load again, once), and the job counts as a failed
attempt. The parent (this loop) does all database and storage writes.

Several workers can run at once (on one machine or many): the queue's SKIP LOCKED claim
guarantees each job goes to one of them.

Tests call run_once(InlineExecutor()) to process a job in the test process itself.
"""
from __future__ import annotations

import logging
import multiprocessing as mp
import time
import traceback
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models import DocumentRuleVersion, Order, Photo, ValidationResult
from app.services import jobs, processing
from app.services.orders import latest_attempt
from app.storage import CONTENT_TYPES, get_storage

log = logging.getLogger("photo_one.worker")


class JobTimeout(Exception):
    pass


# ------------------------------------------------------------------ executors


class InlineExecutor:
    """Runs the function in this process: no timeout. For tests and debugging."""

    def run(self, fn: Callable, args: tuple, timeout_s: float) -> Any:
        return fn(*args)

    def close(self) -> None:
        pass


def warm_models() -> None:
    """Pool initializer: load the models once per child process, before the first job."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s child %(levelname)s %(message)s")
    try:
        from engine.background import get_bg_session
        from engine.face import get_landmarker

        get_landmarker()
        get_bg_session()
        log.info("models loaded")
    except Exception:
        # Missing model files: jobs will fail with the real error (and be retried), which
        # shows up in jobs.error. Don't crash the pool start-up.
        log.exception("could not preload the models")


class PoolExecutor:
    """Runs the function in a single child process, killed and replaced on timeout."""

    def __init__(self, initializer: Callable | None = warm_models):
        self._initializer = initializer
        self._pool = self._new_pool()

    def _new_pool(self):
        # "spawn" = a fresh interpreter (the only option on Windows; also safer with
        # MediaPipe/ONNX threads on Linux than fork).
        return mp.get_context("spawn").Pool(processes=1, initializer=self._initializer)

    def run(self, fn: Callable, args: tuple, timeout_s: float) -> Any:
        res = self._pool.apply_async(fn, args)
        try:
            return res.get(timeout=timeout_s)
        except mp.TimeoutError:
            log.warning("job ran over %ss: restarting the engine process", timeout_s)
            self._pool.terminate()
            self._pool.join()
            self._pool = self._new_pool()
            raise JobTimeout(f"timed out after {timeout_s}s")

    def close(self) -> None:
        self._pool.terminate()
        self._pool.join()


# ------------------------------------------------------------------ one job


def _key(order_id, photo_id, fmt: str) -> str:
    return f"orders/{order_id}/{photo_id}.{fmt}"


def _load_inputs(claimed: jobs.ClaimedJob) -> tuple:
    """(original bytes, rule JSON, subject) for a process_photo job."""
    with SessionLocal() as s:
        photo = s.get(Photo, claimed.photo_id)
        order = s.get(Order, claimed.order_id)
        if photo is None or order is None:
            raise LookupError("photo or order no longer exists")
        version = s.scalar(select(DocumentRuleVersion).where(
            DocumentRuleVersion.document_rule_id == order.document_rule_id,
            DocumentRuleVersion.version == order.rule_version))
        if version is None:
            raise LookupError(f"rule version {order.rule_version} missing")
        return get_storage().open(photo.storage_key), version.rule, order.subject


def _save_outputs(claimed: jobs.ClaimedJob, out: processing.EngineOutput) -> None:
    """Write files to storage, then rows + job status in ONE transaction. If the transaction
    fails (or the claim was lost), the files just written are deleted again."""
    storage = get_storage()
    written: list[str] = []
    try:
        with SessionLocal() as s:
            original = s.get(Photo, claimed.photo_id)
            rows = []
            for f in out.files:
                p = Photo(order_id=claimed.order_id, kind=f.kind, output_id=f.output_id,
                          attempt=original.attempt, format=f.format, width_px=f.width,
                          height_px=f.height, size_kb=max(1, round(len(f.data) / 1024)))
                p.id = uuid.uuid4()  # known now: it is part of the storage key
                p.storage_key = _key(claimed.order_id, p.id, f.format)
                storage.save(p.storage_key, f.data, CONTENT_TYPES[f.format])
                written.append(p.storage_key)
                rows.append(p)
            s.add_all(rows)
            s.add_all(ValidationResult(photo_id=original.id, check_id=c["id"], level=c["level"],
                                       value=c["value"], threshold=c["threshold"],
                                       message=c["message"]) for c in out.checks)
            if not jobs.mark_done(s, claimed, out.report):
                raise RuntimeError("claim lost (job taken over after its lock expired)")
            order = s.get(Order, claimed.order_id)
            # Only the newest upload moves the order on (an older job finishing late must not).
            if order.status == "processing" and latest_attempt(s, order.id) == original.attempt:
                order.status = "ready_for_payment" if out.status == "final" else "reupload_requested"
            s.commit()
    except Exception:
        for key in written:
            storage.delete(key)
        raise


def _on_failed(claimed: jobs.ClaimedJob) -> None:
    """Out of attempts: let the customer upload again."""
    with SessionLocal() as s:
        order = s.get(Order, claimed.order_id)
        original = s.get(Photo, claimed.photo_id)
        if (order and original and order.status == "processing"
                and latest_attempt(s, order.id) == original.attempt):
            order.status = "draft"
            s.commit()


def run_once(executor, compute: Callable = processing.compute) -> bool:
    """Claim and process one job. Returns False if there was nothing to do."""
    s_cfg = get_settings()
    with SessionLocal() as s:
        claimed = jobs.claim(s)
    if claimed is None:
        return False
    log.info("job %s attempt %d: start", claimed.id, claimed.attempts)
    t0 = time.perf_counter()
    try:
        if claimed.job_type != "process_photo":
            raise ValueError(f"unknown job type {claimed.job_type!r}")
        data, rule, subject = _load_inputs(claimed)
        out = executor.run(compute, (data, rule, subject, s_cfg.watermark_text,
                                     s_cfg.preview_max_px, s_cfg.preview_jpeg_quality),
                           s_cfg.job_timeout_s)
        _save_outputs(claimed, out)
        log.info("job %s: done in %.1fs (engine %s/%s)", claimed.id, time.perf_counter() - t0,
                 out.status, out.verdict)
    except Exception as e:
        # The full traceback goes in jobs.error for us; customers only see a generic message.
        detail = traceback.format_exc()
        with SessionLocal() as s:
            status = jobs.mark_error(s, claimed, f"{type(e).__name__}: {e}\n{detail[-1500:]}")
        log.warning("job %s attempt %d failed (%s): %s", claimed.id, claimed.attempts, status, e)
        if status == "failed":
            _on_failed(claimed)
    return True


# ------------------------------------------------------------------ main loop


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    from engine import rules
    from app.services.rules_sync import sync_rules

    rules.init_rules()
    with SessionLocal() as s:
        sync_rules(s)
    s_cfg = get_settings()
    executor = PoolExecutor()
    log.info("worker started (timeout %ss, max attempts %d). Ctrl+C to stop.",
             s_cfg.job_timeout_s, s_cfg.job_max_attempts)
    try:
        while True:
            if not run_once(executor):
                time.sleep(s_cfg.worker_poll_s)  # queue empty: wait a moment
    except KeyboardInterrupt:
        log.info("stopping")
    finally:
        executor.close()


if __name__ == "__main__":
    main()
