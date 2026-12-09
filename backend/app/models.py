"""SQLAlchemy models: one class per table in db/schema.sql.

schema.sql is the source of truth; the Alembic migration builds the same schema, and
tests/test_schema.py fails if these models, the migration or schema.sql drift apart.
Enums are Postgres ENUM types (same names as in schema.sql).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR, BigInteger, Boolean, DateTime, Enum, ForeignKey, Index, Integer, Numeric, Text,
    UniqueConstraint, Uuid, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# ---- enum values (also used by the API for validation) ----
USER_ROLES = ("customer", "admin")
SUBJECTS = ("adult", "child", "infant")
ORDER_STATUSES = ("draft", "processing", "needs_review", "reupload_requested", "ready_for_payment",
                  "pending_payment", "paid", "payment_failed", "cancelled", "refunded")
PHOTO_KINDS = ("original", "mask", "processed", "preview_watermarked", "print_sheet", "debug")
CHECK_LEVELS = ("pass", "warn", "fail")
JOB_STATUSES = ("queued", "processing", "done", "failed")
PAYMENT_STATUSES = ("created", "pending", "completed", "failed", "cancelled", "refunded")
REVIEW_DECISIONS = ("approved", "rejected", "reupload_requested", "corrected")

user_role = Enum(*USER_ROLES, name="user_role")
subject_type = Enum(*SUBJECTS, name="subject_type")
order_status = Enum(*ORDER_STATUSES, name="order_status")
photo_kind = Enum(*PHOTO_KINDS, name="photo_kind")
check_level = Enum(*CHECK_LEVELS, name="check_level")
job_status = Enum(*JOB_STATUSES, name="job_status")
payment_status = Enum(*PAYMENT_STATUSES, name="payment_status")
review_decision = Enum(*REVIEW_DECISIONS, name="review_decision")

TZ = DateTime(timezone=True)
NOW = func.now()
UUID_DEFAULT = text("gen_random_uuid()")


class Base(DeclarativeBase):
    pass


def uuid_pk() -> Mapped[uuid.UUID]:
    # default= fills the id in Python too, so it is known before the INSERT (handy for storage keys).
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4, server_default=UUID_DEFAULT)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    mobile: Mapped[str | None] = mapped_column(Text)
    password_hash: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str] = mapped_column(user_role, nullable=False, server_default="customer", default="customer")
    is_guest: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(TZ)
    # Every session token carries the version it was made with; logout adds 1, so every token
    # made before (on any device) stops working at once (see app/deps.py optional_user).
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)

    __table_args__ = (
        # One registered account per email (case-insensitive); guest rows may repeat it.
        Index("uq_users_email_registered", func.lower(email), unique=True,
              postgresql_where=text("NOT is_guest")),
    )


class Country(Base):
    __tablename__ = "countries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(CHAR(2), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)


class DocumentRule(Base):
    __tablename__ = "document_rules"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    country_id: Mapped[int] = mapped_column(ForeignKey("countries.id"), nullable=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    doc_type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    rule: Mapped[dict] = mapped_column(JSONB, nullable=False)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    needs_confirmation: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Price: settings table, key 'prices' (app/services/settings_store.py).
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)


class DocumentRuleVersion(Base):
    __tablename__ = "document_rule_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_rule_id: Mapped[int] = mapped_column(ForeignKey("document_rules.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    rule: Mapped[dict] = mapped_column(JSONB, nullable=False)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    change_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    __table_args__ = (UniqueConstraint("document_rule_id", "version"),)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    document_rule_id: Mapped[int] = mapped_column(ForeignKey("document_rules.id"), nullable=False)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    subject: Mapped[str] = mapped_column(subject_type, nullable=False, server_default="adult", default="adult")
    declarations: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"), default=dict)
    status: Mapped[str] = mapped_column(order_status, nullable=False, server_default="draft", default="draft")
    price_aed: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    points_redeemed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    amount_due_aed: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    # Engine verdict of the latest upload (pass/warn/fail); None before the first result.
    verdict: Mapped[str | None] = mapped_column(check_level)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    paid_at: Mapped[datetime | None] = mapped_column(TZ)
    # Set when the final files are handed to the customer (at payment, or after admin review).
    released_at: Mapped[datetime | None] = mapped_column(TZ)
    expires_at: Mapped[datetime | None] = mapped_column(TZ)

    __table_args__ = (
        Index("idx_orders_user", "user_id"),
        Index("idx_orders_status", "status"),
    )


class Photo(Base):
    __tablename__ = "photos"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(photo_kind, nullable=False)
    output_id: Mapped[str | None] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    format: Mapped[str] = mapped_column(Text, nullable=False)
    width_px: Mapped[int | None] = mapped_column(Integer)
    height_px: Mapped[int | None] = mapped_column(Integer)
    size_kb: Mapped[int | None] = mapped_column(Integer)
    # Admin override of a FAIL verdict (originals only): who approved it, and when.
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(TZ)
    deleted_at: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    __table_args__ = (Index("idx_photos_order", "order_id"),)


class ValidationResult(Base):
    __tablename__ = "validation_results"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    photo_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("photos.id", ondelete="CASCADE"), nullable=False)
    check_id: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str] = mapped_column(check_level, nullable=False)
    value: Mapped[object | None] = mapped_column(JSONB)
    threshold: Mapped[object | None] = mapped_column(JSONB)
    message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    __table_args__ = (
        Index("idx_validation_photo", "photo_id"),
        Index("idx_validation_check", "check_id"),
    )


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = uuid_pk()
    # None for jobs that belong to no order (e.g. the email-verification email).
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    photo_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("photos.id", ondelete="CASCADE"))
    job_type: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSONB)   # job input (send_email, force_final)
    status: Mapped[str] = mapped_column(job_status, nullable=False, server_default="queued", default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSONB)
    run_after: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    locked_until: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    started_at: Mapped[datetime | None] = mapped_column(TZ)
    finished_at: Mapped[datetime | None] = mapped_column(TZ)
    __table_args__ = (
        Index("idx_jobs_status", "status", "run_after"),
        Index("idx_jobs_photo", "photo_id"),
    )


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    provider_payment_id: Mapped[str] = mapped_column(Text, nullable=False)
    amount_aed: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    # Points this checkout session used (the order takes the terms of the session that was paid).
    points_redeemed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    status: Mapped[str] = mapped_column(payment_status, nullable=False, server_default="created", default="created")
    # Money received that could not be applied (order already paid / not payable): refund it.
    needs_refund: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    __table_args__ = (UniqueConstraint("provider", "provider_payment_id"),
                      Index("idx_payments_needs_refund", "order_id", postgresql_where=text("needs_refund")))


class WebhookEvent(Base):
    __tablename__ = "webhook_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    event_key: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    processed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    received_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    __table_args__ = (UniqueConstraint("provider", "event_key"),)


class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    photo_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("photos.id", ondelete="SET NULL"))
    admin_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    decision: Mapped[str] = mapped_column(review_decision, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)


class RewardLedger(Base):
    __tablename__ = "reward_ledger"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"))
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    __table_args__ = (UniqueConstraint("order_id", "reason"), Index("idx_reward_user", "user_id"))


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)


class EmailLog(Base):
    __tablename__ = "email_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    to_email: Mapped[str] = mapped_column(Text, nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str | None] = mapped_column(Text)
    provider_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="queued", default="queued")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    sent_at: Mapped[datetime | None] = mapped_column(TZ)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    admin_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)        # e.g. 'order.approve'
    target_type: Mapped[str] = mapped_column(Text, nullable=False)   # 'order' | 'document' | 'setting'
    target_id: Mapped[str] = mapped_column(Text, nullable=False)
    before: Mapped[object | None] = mapped_column(JSONB)
    after: Mapped[object | None] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, nullable=False, server_default=NOW)
    __table_args__ = (Index("idx_audit_created", "created_at"),)
