"""Background worker: python -m app.worker   (run from backend\\, next to the API)
                   python -m app.worker --only send_email    (a worker for one job type)

Loop: claim a job from the jobs table -> run it -> record the result. Job types:
    process_photo   the engine (in the child process, see below) -> files, checks, report,
                    then the order's next status (app/services/order_flow.py)
    render_final    after payment / approval: the final files again with FINAL_BG_MODEL (slow,
                    own timeout), then the order is released; falls back to the process_photo
                    files if that model fails. Run it in a second worker so photo checks never
                    wait behind it:  python -m app.worker --only render_final
    send_email      render + send one queued email (in this process: it is quick I/O)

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
from app import emails
from app.models import DocumentRuleVersion, Job, Order, Photo, ValidationResult
from app.services import jobs, order_flow, processing
from app.services.orders import FINAL_KINDS, latest_attempt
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


def full_speed() -> bool:
    """Windows: opt THIS process out of power throttling (EcoQoS), so the engine runs at full
    speed even when the worker's window is not in front. Windows otherwise decides by itself,
    and on battery it puts a background window's process on the slow efficiency cores at a
    low clock (a preview took 60-84 s instead of ~9 s). Called by the worker and by each engine
    process it starts (the setting is per process; a process re-made after a timeout calls it
    again). Returns True if it was set; False on other systems or with WORKER_FULL_SPEED off."""
    import sys

    if sys.platform != "win32" or not get_settings().worker_full_speed:
        return False
    import ctypes
    from ctypes import wintypes

    class PowerThrottlingState(ctypes.Structure):    # PROCESS_POWER_THROTTLING_STATE
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG),
                    ("StateMask", wintypes.ULONG)]

    process_power_throttling = 4                      # PROCESS_INFORMATION_CLASS value
    execution_speed = 0x1                             # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    # ControlMask = "I decide execution speed", StateMask 0 = "do not throttle it".
    state = PowerThrottlingState(1, execution_speed, 0)
    ok = bool(k32.SetProcessInformation(k32.GetCurrentProcess(), process_power_throttling,
                                        ctypes.byref(state), ctypes.sizeof(state)))
    if not ok:
        log.warning("could not opt out of power throttling (error %d)", ctypes.get_last_error())
    return ok


def warm_models() -> None:
    """Pool initializer: load the models once per child process, before the first job."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s child %(levelname)s %(message)s")
    full_speed()                     # this child does the engine work: never throttled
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
            order = s.get(Order, claimed.order_id, with_for_update=True)
            # Only the newest upload moves the order on (an older job finishing late must not).
            if order.status == "processing" and latest_attempt(s, order.id) == original.attempt:
                order_flow.after_processing(s, order, out.status, out.verdict,
                                            _force_final(claimed), out.report)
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
            order_flow.after_job_gave_up(order)
            s.commit()


def _on_final_failed(claimed: jobs.ClaimedJob) -> None:
    """render_final out of attempts: release the preview-model files anyway (paid customer)."""
    with SessionLocal() as s:
        order = s.get(Order, claimed.order_id, with_for_update=True)
        original = s.get(Photo, claimed.photo_id)
        if (order and original and order_flow.awaiting_final(order)
                and latest_attempt(s, order.id) == original.attempt):
            log.warning("job %s: render_final gave up, releasing the preview-model files", claimed.id)
            order_flow.hand_out(s, order)
            s.commit()


def _force_final(claimed: jobs.ClaimedJob) -> bool:
    return bool((claimed.payload or {}).get("force_final"))


def _studio(claimed: jobs.ClaimedJob) -> str | None:
    """The demo studio look this job was queued with (jobs.enqueue stamps it), so the photo
    is made in the mode the API and the camera guide were in, whatever this worker's own
    DEMO_STUDIO says. Older jobs without the stamp: this worker's setting."""
    payload = claimed.payload or {}
    own = processing.studio_strength()
    if "studio" not in payload:
        return own
    if payload["studio"] != own:
        log.info("job %s: studio mode %s (from the job; this worker's own setting: %s)",
                 claimed.id, payload["studio"] or "off", own or "off")
    return payload["studio"]


def _run_process_photo(claimed: jobs.ClaimedJob, executor, compute: Callable) -> str:
    s_cfg = get_settings()
    data, rule, subject = _load_inputs(claimed)
    out = executor.run(compute, (data, rule, subject, s_cfg.watermark_text, s_cfg.preview_max_px,
                                 s_cfg.preview_jpeg_quality, _force_final(claimed), _studio(claimed)),
                       s_cfg.job_timeout_s)
    _save_outputs(claimed, out)
    return f"engine {out.status}/{out.verdict}"


def _run_render_final(claimed: jobs.ClaimedJob, executor, compute: Callable) -> str:
    """Re-make the final files with the final background model, then release the order.

    Whatever happens to the model (error, out of memory, timeout, or a result that is not
    deliverable), the customer gets files: the preview-model files made by process_photo stay
    and are released, and the reason is logged and kept in jobs.result. Only a failure in OUR
    part (database, storage) makes the job retry.
    """
    s_cfg = get_settings()
    with SessionLocal() as s:
        order = s.get(Order, claimed.order_id)
        original = s.get(Photo, claimed.photo_id)
        current = (order is not None and original is not None and order_flow.awaiting_final(order)
                   and latest_attempt(s, order.id) == original.attempt)
    if not current:
        # Refunded, re-uploaded or already released meanwhile: nothing to do.
        with SessionLocal() as s:
            if not jobs.mark_done(s, claimed, {"skipped": "order no longer waiting for its final files"}):
                raise RuntimeError("claim lost (job taken over after its lock expired)")
            s.commit()
        return "skipped (order changed)"

    model = s_cfg.final_bg_model
    data, rule, subject = _load_inputs(claimed)
    out, reason = None, None
    try:
        out = executor.run(compute, (data, rule, subject, _force_final(claimed), model,
                                     s_cfg.final_model_keep_loaded, _studio(claimed)),
                           s_cfg.final_job_timeout_s)
        if not out.deliverable:
            reason = f"final model result not deliverable (status {out.status}, verdict {out.verdict})"
            out = None
    except Exception as e:  # noqa: BLE001 - any model failure falls back, see docstring
        reason = f"{type(e).__name__}: {e}"[:500]
    if reason:
        log.warning("job %s: final render with %s failed, releasing the preview-model files: %s",
                    claimed.id, model, reason)
    _save_final(claimed, out, {"final_model": out.model if out else _preview_model(),
                               "requested_model": model, "fallback_reason": reason,
                               "seconds": out.seconds if out else None})
    return f"final {'with ' + model if out else 'FALLBACK to preview model'}"


def _preview_model() -> str:
    """The model process_photo made the (fallback) files with."""
    from engine import config as engine_config

    return engine_config.BG_MODEL


def _save_final(claimed: jobs.ClaimedJob, out, result: dict) -> None:
    """New final files (if any) replace the attempt's preview-model ones, and the order is
    released, in ONE transaction; files written are deleted again if it fails."""
    storage = get_storage()
    written: list[str] = []
    try:
        with SessionLocal() as s:
            order = s.get(Order, claimed.order_id, with_for_update=True)
            original = s.get(Photo, claimed.photo_id)
            if out is not None:
                # Retire the preview-model finals of this attempt (kept on disk, like any
                # retired output; see admin approve), then add the new ones.
                for p in s.scalars(select(Photo).where(
                        Photo.order_id == order.id, Photo.attempt == original.attempt,
                        Photo.kind.in_(FINAL_KINDS), Photo.deleted_at.is_(None))):
                    p.deleted_at = order_flow.now()
                for f in out.files:
                    p = Photo(order_id=order.id, kind=f.kind, output_id=f.output_id, attempt=original.attempt,
                              format=f.format, width_px=f.width, height_px=f.height,
                              size_kb=max(1, round(len(f.data) / 1024)))
                    p.id = uuid.uuid4()
                    p.storage_key = _key(order.id, p.id, f.format)
                    storage.save(p.storage_key, f.data, CONTENT_TYPES[f.format])
                    written.append(p.storage_key)
                    s.add(p)
            if not jobs.mark_done(s, claimed, result):
                raise RuntimeError("claim lost (job taken over after its lock expired)")
            # Re-check under the row lock: a refund may have landed while the model ran.
            if order_flow.awaiting_final(order) and latest_attempt(s, order.id) == original.attempt:
                order_flow.hand_out(s, order)
            s.commit()
    except Exception:
        for key in written:
            storage.delete(key)
        raise


def _run_send_email(claimed: jobs.ClaimedJob, executor, compute: Callable) -> str:
    with SessionLocal() as s:
        provider_id = emails.send_queued(s, claimed.payload or {}, claimed.final_attempt)
    with SessionLocal() as s:
        if not jobs.mark_done(s, claimed, {"provider_id": provider_id}):
            raise RuntimeError("claim lost (job taken over after its lock expired)")
        s.commit()
    return f"email sent ({provider_id})"


# job_type -> handler(claimed, executor, compute) -> short log text
HANDLERS: dict[str, Callable] = {
    "process_photo": _run_process_photo,
    "render_final": _run_render_final,
    "send_email": _run_send_email,
}


def run_once(executor, compute: Callable = processing.compute,
             job_types: tuple[str, ...] | None = None,
             compute_final: Callable = processing.compute_final) -> bool:
    """Claim and process one job (of these types, if given). False if there was nothing to do.
    compute / compute_final: the engine functions (tests pass fakes)."""
    with SessionLocal() as s:
        claimed = jobs.claim(s, job_types)
    if claimed is None:
        return False
    log.info("job %s attempt %d: start", claimed.id, claimed.attempts)
    t0 = time.perf_counter()
    try:
        handler = HANDLERS.get(claimed.job_type)
        if handler is None:
            raise ValueError(f"unknown job type {claimed.job_type!r}")
        what = handler(claimed, executor, compute_final if claimed.job_type == "render_final" else compute)
        log.info("job %s (%s): done in %.1fs, %s", claimed.id, claimed.job_type,
                 time.perf_counter() - t0, what)
    except Exception as e:
        # The full traceback goes in jobs.error for us; customers only see a generic message.
        detail = traceback.format_exc()
        with SessionLocal() as s:
            status = jobs.mark_error(s, claimed, f"{type(e).__name__}: {e}\n{detail[-1500:]}")
        log.warning("job %s attempt %d failed (%s): %s", claimed.id, claimed.attempts, status, e)
        if status == "failed" and claimed.job_type == "process_photo":
            _on_failed(claimed)
        elif status == "failed" and claimed.job_type == "render_final":
            _on_final_failed(claimed)
    return True


# ------------------------------------------------------------------ startup recovery


def recover_stuck_finals() -> list[tuple[uuid.UUID, str]]:
    """Paid orders waiting for final files that no job will ever make: give them a way out.

    Normally a paid, unreleased order always has a render_final job on its way. It can be left
    with none if something failed outside a job's own transaction, e.g. the disk filled up
    while _on_final_failed was releasing the fallback files, or the worker was killed between
    marking the job failed and releasing. Such a customer would wait forever on "Preparing your
    final photo". At start-up, for each one:
      - no render_final ever failed for this upload (and a final model is set): queue a fresh one;
      - otherwise: release the preview-model files now (as _on_final_failed would have).
    A job still queued or processing is left alone: jobs.claim retakes a processing job whose
    worker died once its lock expires. Returns (order id, "requeued" | "released") per order.
    """
    s_cfg = get_settings()
    done: list[tuple[uuid.UUID, str]] = []
    with SessionLocal() as s:
        candidates = s.scalars(select(Order.id).where(Order.status == "paid",
                                                      Order.released_at.is_(None))).all()
        for order_id in candidates:
            # Row lock, re-read: two workers starting together handle each order once (the
            # second waits here, then sees the first one's new job and skips).
            order = s.get(Order, order_id, with_for_update=True, populate_existing=True)
            original = order_flow.latest_original(s, order_id)
            if order is None or original is None or not order_flow.awaiting_final(order):
                s.rollback()
                continue
            statuses = set(s.scalars(select(Job.status).where(Job.photo_id == original.id,
                                                              Job.job_type == "render_final")))
            if statuses & {"queued", "processing"}:
                s.rollback()  # on its way
                continue
            if s_cfg.final_bg_model and "failed" not in statuses:
                jobs.enqueue(s, order.id, original.id, job_type="render_final",
                             payload={"force_final": original.approved_at is not None})
                action = "requeued"
            else:
                order_flow.hand_out(s, order)
                action = "released"
            s.commit()
            log.warning("order %s was paid but stuck waiting for its final files: %s", order_id, action)
            done.append((order_id, action))
    return done


# ------------------------------------------------------------------ main loop


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Photo One background worker")
    parser.add_argument("--only", action="append", choices=sorted(HANDLERS),
                        help="only take jobs of this type (repeatable); default: all types")
    only = tuple(parser.parse_args(argv).only or ()) or None
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    from engine import rules
    from app.services.rules_sync import sync_rules

    rules.init_rules()
    with SessionLocal() as s:
        sync_rules(s)
    try:
        recover_stuck_finals()
    except Exception:  # noqa: BLE001 - never stop the worker from starting; retried next start
        log.exception("startup recovery of stuck paid orders failed")
    s_cfg = get_settings()
    log.info("power throttling: %s", "off (full speed)" if full_speed() else "left to the system")
    executor = PoolExecutor()
    log.info("worker started (job types: %s, timeout %ss, max attempts %d). Ctrl+C to stop.",
             ", ".join(only or HANDLERS), s_cfg.job_timeout_s, s_cfg.job_max_attempts)
    # Said at start-up so a demo can be checked at a glance: a worker started without
    # DEMO_STUDIO makes normal document photos, previews included. Each engine job carries
    # the mode it was queued with (jobs.enqueue) and that wins; this is the fallback.
    from app.services.processing import studio_strength
    studio = studio_strength()
    log.info("demo studio mode: %s", f"ON ({studio})" if studio else "off (normal document photos)")
    try:
        while True:
            if not run_once(executor, job_types=only):
                time.sleep(s_cfg.worker_poll_s)  # queue empty: wait a moment
    except KeyboardInterrupt:
        log.info("stopping")
    finally:
        executor.close()


if __name__ == "__main__":
    main()
