r"""The job queue: rows in the jobs table, claimed with SELECT ... FOR UPDATE SKIP LOCKED.

Life of a job:  queued --claim--> processing --done--> done
                                       \--error--> queued again (after a backoff), until
                                                   attempts == job_max_attempts --> failed

claim() is ONE short transaction: it picks the oldest runnable job, marks it processing and
commits at once. The slow engine work then runs with no transaction open.
- FOR UPDATE locks the chosen row; SKIP LOCKED makes another worker's claim skip rows that are
  locked right now instead of waiting, so two workers never get the same job.
- locked_until: if a worker dies mid-job the row would stay "processing" forever, so a
  processing job whose locked_until has passed can be claimed again (counts as an attempt).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Job

_CLAIM = """
    UPDATE jobs
       SET status = 'processing',
           attempts = attempts + 1,
           started_at = now(),
           locked_until = now() + make_interval(secs => CASE WHEN job_type = 'render_final'
                                                             THEN :final_lock_s ELSE :lock_s END)
     WHERE id = (
            SELECT id FROM jobs
             WHERE ((status = 'queued' AND run_after <= now())
                    OR (status = 'processing' AND locked_until < now())){types}
             ORDER BY created_at
             LIMIT 1
             FOR UPDATE SKIP LOCKED)
 RETURNING id, order_id, photo_id, job_type, attempts, payload
"""
CLAIM_SQL = text(_CLAIM.format(types=""))
# Same, limited to some job types (python -m app.worker --only send_email).
CLAIM_TYPES_SQL = text(_CLAIM.format(types="\n               AND job_type = ANY(:types)"))


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    order_id: uuid.UUID | None
    photo_id: uuid.UUID | None
    job_type: str
    attempts: int   # including this one
    payload: dict | None = None

    @property
    def final_attempt(self) -> bool:
        """True if a failure now would be the last one (no retry after it)."""
        return self.attempts >= get_settings().job_max_attempts


# Jobs that run the engine: they carry the demo studio mode in payload["studio"].
ENGINE_JOBS = ("process_photo", "render_final")


def studio_look() -> str | None:
    """This process's demo studio mode (engine config STUDIO_LOOK) when DEMO_STUDIO is on,
    else None (normal document photos)."""
    from engine import config as engine_config

    return engine_config.STUDIO_LOOK if get_settings().demo_studio else None


def _studio_for(session: Session, job_type: str, photo_id: uuid.UUID | None) -> str | None:
    """The studio mode an engine job must use. process_photo: the mode of the process that
    queues it (the API, whose /documents answer the camera guide was framed with).
    render_final: the mode of that photo's process_photo job, so the paid files are made
    like the preview the customer saw; the current mode if that job has no stamp."""
    if job_type == "render_final" and photo_id is not None:
        payload = session.scalar(select(Job.payload).where(
            Job.photo_id == photo_id, Job.job_type == "process_photo").order_by(Job.created_at.desc()).limit(1))
        if payload and "studio" in payload:
            return payload["studio"]
    return studio_look()


def enqueue(session: Session, order_id: uuid.UUID | None, photo_id: uuid.UUID | None,
            job_type: str = "process_photo", payload: dict | None = None) -> Job:
    """Add a job (caller commits, so the job is created in the same transaction as its photo).

    Engine jobs get payload["studio"] (look or None) stamped here: the worker follows the
    job's stamp, not its own DEMO_STUDIO setting. A worker started without DEMO_STUDIO (or
    left over from an earlier run) used to make square passport photos while the API and
    the camera guide were in studio mode."""
    if job_type in ENGINE_JOBS:
        payload = dict(payload or {})
        if "studio" not in payload:
            payload["studio"] = _studio_for(session, job_type, photo_id)
    job = Job(order_id=order_id, photo_id=photo_id, job_type=job_type, status="queued",
              payload=payload)
    session.add(job)
    return job


def claim(session: Session, job_types: tuple[str, ...] | None = None) -> ClaimedJob | None:
    """Take the next runnable job (of these types, if given), or None. Commits."""
    s = get_settings()
    # The lock must outlast the job's own timeout, and render_final has a longer one.
    params: dict = {"lock_s": s.job_timeout_s + s.job_lock_grace_s,
                    "final_lock_s": s.final_job_timeout_s + s.job_lock_grace_s}
    if job_types:
        params["types"] = list(job_types)
    row = session.execute(CLAIM_TYPES_SQL if job_types else CLAIM_SQL, params).first()
    session.commit()
    return ClaimedJob(*row) if row else None


def backoff_s(attempts: int) -> int:
    """Seconds to wait before the next try after `attempts` failed tries."""
    steps = get_settings().job_retry_backoff_s
    return steps[min(attempts, len(steps)) - 1] if steps else 0


def _owned(session: Session, claimed: ClaimedJob) -> Job | None:
    """The job row, locked, if this claim still owns it. A worker that ran past locked_until
    may have lost the job to another worker (a newer attempt): it must not overwrite that."""
    # populate_existing: always re-read the row, never trust a copy cached in this session.
    job = session.get(Job, claimed.id, with_for_update=True, populate_existing=True)
    if job is None or job.status != "processing" or job.attempts != claimed.attempts:
        return None
    return job


def mark_done(session: Session, claimed: ClaimedJob, result: dict) -> bool:
    """Caller commits (together with the job's outputs). False if the claim was lost."""
    job = _owned(session, claimed)
    if job is None:
        return False
    job.status, job.result, job.error = "done", result, None
    job.finished_at, job.locked_until = datetime.now(timezone.utc), None
    return True


def mark_error(session: Session, claimed: ClaimedJob, error: str) -> str | None:
    """Record a failed attempt: back to the queue after a backoff, or 'failed' when out of
    attempts. Returns the new status (None if the claim was lost). Commits."""
    job = _owned(session, claimed)
    if job is None:
        session.rollback()
        return None
    now = datetime.now(timezone.utc)
    job.error = error[:2000]
    job.locked_until = None
    if job.attempts >= get_settings().job_max_attempts:
        job.status, job.finished_at = "failed", now
    else:
        job.status, job.run_after = "queued", now + timedelta(seconds=backoff_s(job.attempts))
    session.commit()
    return job.status
