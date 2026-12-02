# Design Decisions

Short log of design choices: what was chosen and why.

## 2026-12-02 — FastAPI for the backend
**What:** Python FastAPI app (`backend/app/`), served by uvicorn.
**Why:** The image engine (OpenCV, MediaPipe, rembg) is Python, so a Python API can call it
directly with no extra service or language boundary. FastAPI's Pydantic models fit our
structured validation results (`{id, passed, value, threshold, message_for_user}`), it
generates OpenAPI docs automatically, and it supports async for webhook/IO-bound endpoints.

## 2026-12-02 — PostgreSQL as the database
**What:** PostgreSQL 16 (local install for development), accessed via SQLAlchemy 2 + psycopg 3.
**Why:** Orders, payments and webhook events need real transactions and constraints
(e.g. unique webhook event IDs for idempotency). JSONB stores country rule objects as data
while staying queryable. It is free, mature, available on every host, and already installed.

## 2026-12-02 — No Redis; job queue in Postgres
**What:** No Redis or separate broker. Background jobs (image processing, emails) live in the
`jobs` table (`backend/db/schema.sql`). Workers claim jobs with
`SELECT ... FOR UPDATE SKIP LOCKED`.
**Why:** One less service to install, run, secure and pay for. `SKIP LOCKED` lets several
workers pull jobs concurrently without two of them grabbing the same row. Creating a job can
happen in the same transaction as the order/photo row, so a job never exists without its data
(or vice versa). Our volume is far below the point where Postgres as a queue becomes a bottleneck.
