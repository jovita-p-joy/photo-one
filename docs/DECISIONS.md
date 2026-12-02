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

## 2026-12-02 — Country rules validated strictly at startup
**What:** `backend/engine/rules.py` loads every `engine/rules/*.json` file once when the API
starts, into Pydantic models with `extra="forbid"` (unknown fields are errors), then runs
consistency checks: `head.height_pct` is 0–100 with min < max; if `head.height_mm` is given it
must match `height_pct` within 0.2 for each print output; `edits_allowed: false` means
`background.target` must be null. Any failure raises `RulesError` naming the file, field and
document, and the server does not start. Endpoints serve the rules from memory.
**Why:** The rules decide the size and checks of a photo a customer pays for. A typo such as
`heigth_pct` would otherwise be silently ignored and the engine would use a wrong or default
value. Failing at startup makes a bad file impossible to miss, costs nothing at request time,
and the error says exactly what to fix. The mm-vs-% check catches copy mistakes in data that
was researched by hand from many sources (it already found one: `ae-emirates-id`).
