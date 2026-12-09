"""Photo upload and processing status."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_session
from app.deps import current_user, load_order_for
from app.models import Job, Photo, User
from app.ratelimit import client_ip, limiter
from app.services import jobs, order_flow
from app.services.orders import UPLOADABLE, latest_attempt
from app.services.uploads import UploadError, clean_upload
from app.storage import get_storage

router = APIRouter(prefix="/api/photos", tags=["photos"])

# Shown instead of the internal error when processing gave up.
FAILED_MESSAGE = "Something went wrong while processing your photo. Please upload it again."


class UploadOut(BaseModel):
    photo_id: uuid.UUID
    order_id: uuid.UUID
    attempt: int
    job_status: str


class JobOut(BaseModel):
    status: str           # queued | processing | done | failed
    attempts: int
    error: str | None     # customer-safe message (only when failed)


class PhotoStatusOut(BaseModel):
    photo_id: uuid.UUID
    order_id: uuid.UUID
    job: JobOut | None
    # When done: {status, verdict, document, checks:[{id, passed, level, value, threshold,
    # message_for_user}], messages:[{id, level, message_for_user}]}
    report: dict | None


async def _read_limited(file: UploadFile, limit: int) -> bytes:
    """Read at most limit + 1 bytes: enough to know the file is too big, without reading more."""
    return await file.read(limit + 1)


@router.post("", response_model=UploadOut, status_code=202)
async def upload_photo(request: Request, order_id: uuid.UUID = Form(...), file: UploadFile = File(...),
                       session: Session = Depends(get_session),
                       user: User = Depends(current_user)) -> UploadOut:
    s = get_settings()
    per_ip, per_user = s.upload_rates()
    limiter.check(f"upload:ip:{client_ip(request)}", per_ip, s.upload_rate_window_s)
    limiter.check(f"upload:user:{user.id}", per_user, s.upload_rate_window_s)

    order = load_order_for(session, user, order_id)
    if order.status not in UPLOADABLE:
        raise HTTPException(409, "A photo can't be uploaded for this order right now.")

    data = await _read_limited(file, s.upload_max_bytes)
    try:
        clean = clean_upload(data)  # CPU work, but short; the slow engine runs in the worker
    except UploadError as e:
        raise HTTPException(e.status, e.message)

    attempt = (latest_attempt(session, order.id) or 0) + 1
    photo = Photo(id=uuid.uuid4(), order_id=order.id, kind="original", attempt=attempt, format="jpg",
                  width_px=clean.width, height_px=clean.height,
                  size_kb=max(1, round(len(clean.jpeg) / 1024)))
    photo.storage_key = f"orders/{order.id}/{photo.id}.jpg"
    storage = get_storage()
    storage.save(photo.storage_key, clean.jpeg, "image/jpeg")
    try:
        # Photo, job and order status in one transaction: a job never exists without its photo.
        session.add(photo)
        session.flush()
        job = jobs.enqueue(session, order.id, photo.id)
        order_flow.set_status(order, "processing")
        order.verdict = None  # the new photo has no verdict yet (checkout waits for it)
        session.commit()
    except Exception:
        session.rollback()
        storage.delete(photo.storage_key)
        raise
    return UploadOut(photo_id=photo.id, order_id=order.id, attempt=attempt, job_status=job.status)


@router.get("/{photo_id}", response_model=PhotoStatusOut)
def photo_status(photo_id: uuid.UUID, response: Response, session: Session = Depends(get_session),
                 user: User = Depends(current_user)) -> PhotoStatusOut:
    """Poll this after uploading until job.status is done or failed."""
    photo = session.get(Photo, photo_id)
    if photo is None or photo.kind != "original":
        raise HTTPException(404, "Photo not found.")
    load_order_for(session, user, photo.order_id)  # 404 unless the caller may see the order
    # The photo's check job (a later render_final job for the same photo is not its status).
    job = session.scalar(select(Job).where(Job.photo_id == photo.id, Job.job_type == "process_photo")
                         .order_by(Job.created_at.desc()))
    response.headers["Cache-Control"] = "no-store"
    job_out = None
    if job is not None:
        job_out = JobOut(status=job.status, attempts=job.attempts,
                         error=FAILED_MESSAGE if job.status == "failed" else None)
    return PhotoStatusOut(photo_id=photo.id, order_id=photo.order_id, job=job_out,
                          report=job.result if job is not None and job.status == "done" else None)
