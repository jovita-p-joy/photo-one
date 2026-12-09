-- =====================================================================
-- Photo One — Passport & Visa Photo App
-- PostgreSQL schema (source of truth). No Redis: the job queue is the
-- jobs table (SELECT ... FOR UPDATE SKIP LOCKED), rate limits are in-process.
-- The Alembic migrations (backend/alembic) build exactly this schema;
-- tests/test_schema.py checks both against the SQLAlchemy models.
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";  -- gen_random_uuid()

-- ---------- Enums ----------
CREATE TYPE user_role       AS ENUM ('customer', 'admin');
-- child = under 10, infant = under 1 (mapped to the rule's child relaxations).
CREATE TYPE subject_type    AS ENUM ('adult', 'child', 'infant');
CREATE TYPE order_status    AS ENUM (
  'draft',             -- country/document chosen, no photo yet
  'processing',        -- photo uploaded, engine job running
  'needs_review',      -- low confidence -> admin review queue
  'reupload_requested',-- admin or engine asked for a new photo
  'ready_for_payment', -- watermarked preview available
  'pending_payment',   -- payment created, waiting for webhook
  'paid',              -- webhook confirmed; downloads unlocked
  'payment_failed',
  'cancelled',
  'refunded'           -- admin refunded; files withdrawn, points reversed
);
CREATE TYPE photo_kind      AS ENUM ('original', 'mask', 'processed', 'preview_watermarked', 'print_sheet',
                                     'debug');  -- check overlay, admin only
CREATE TYPE check_level     AS ENUM ('pass', 'warn', 'fail');
CREATE TYPE job_status      AS ENUM ('queued', 'processing', 'done', 'failed');
CREATE TYPE payment_status  AS ENUM ('created', 'pending', 'completed', 'failed', 'cancelled', 'refunded');
CREATE TYPE review_decision AS ENUM ('approved', 'rejected', 'reupload_requested', 'corrected');

-- ---------- Users ----------
-- Guests (is_guest) give only an email: no name, mobile or password.
-- One registered account per email; guest rows may repeat an email
-- (the same person can order twice as a guest).
CREATE TABLE users (
  id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name           TEXT,
  email          TEXT        NOT NULL,
  mobile         TEXT,
  password_hash  TEXT,
  role           user_role   NOT NULL DEFAULT 'customer',
  is_guest       BOOLEAN     NOT NULL DEFAULT FALSE,
  email_verified_at TIMESTAMPTZ,            -- proves the email: links earlier guest orders
  token_version  INTEGER NOT NULL DEFAULT 0, -- in every session token; logout adds 1 (revokes them)
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_users_email_registered ON users (lower(email)) WHERE NOT is_guest;

-- ---------- Countries & document rules ----------
CREATE TABLE countries (
  id          SERIAL PRIMARY KEY,
  code        CHAR(2)  NOT NULL UNIQUE,     -- ISO code; 'EU' used for Schengen
  name        TEXT     NOT NULL,
  is_active   BOOLEAN  NOT NULL DEFAULT TRUE,
  sort_order  INT      NOT NULL DEFAULT 0
);

-- One row per document (e.g. "UAE Visa", "Canada Passport").
-- The full rule lives in JSONB because fields differ between countries
-- (outputs, child relaxations, edit policy...). It is validated by a
-- Pydantic model in the backend before saving. See engine/rules/README.md.
CREATE TABLE document_rules (
  id                  SERIAL PRIMARY KEY,
  country_id          INT     NOT NULL REFERENCES countries(id),
  slug                TEXT    NOT NULL UNIQUE,          -- e.g. 'ae-visa'
  doc_type            TEXT    NOT NULL,                 -- 'passport' | 'visa' | 'id_card'
  name                TEXT    NOT NULL,
  rule                JSONB   NOT NULL,
  current_version     INT     NOT NULL DEFAULT 1,
  needs_confirmation  BOOLEAN NOT NULL DEFAULT FALSE,   -- shows "to confirm" badge in admin
  is_active           BOOLEAN NOT NULL DEFAULT TRUE,
  updated_by          UUID    REFERENCES users(id),
  updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Every edit creates a version, so each order records exactly which rule
-- produced its photo (audit trail; safe to edit rules while orders run).
CREATE TABLE document_rule_versions (
  id                SERIAL PRIMARY KEY,
  document_rule_id  INT   NOT NULL REFERENCES document_rules(id),
  version           INT   NOT NULL,
  rule              JSONB NOT NULL,
  changed_by        UUID  REFERENCES users(id),
  change_note       TEXT,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (document_rule_id, version)
);

-- ---------- Orders ----------
CREATE TABLE orders (
  id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            UUID         NOT NULL REFERENCES users(id),
  document_rule_id   INT          NOT NULL REFERENCES document_rules(id),
  rule_version       INT          NOT NULL,
  subject            subject_type NOT NULL DEFAULT 'adult',
  declarations       JSONB        NOT NULL DEFAULT '{}',  -- e.g. {"religious_head_covering": true, "medical_glasses": false}
  status             order_status NOT NULL DEFAULT 'draft',
  price_aed          NUMERIC(10,2) NOT NULL,
  points_redeemed    INT          NOT NULL DEFAULT 0,
  amount_due_aed     NUMERIC(10,2) NOT NULL,
  confidence         NUMERIC(4,3),                       -- overall engine confidence 0..1
  verdict            check_level,                        -- engine verdict of the latest upload
  created_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
  paid_at            TIMESTAMPTZ,
  released_at        TIMESTAMPTZ,                        -- final files handed out (after review if needed)
  expires_at         TIMESTAMPTZ                          -- photos auto-deleted after this
);
CREATE INDEX idx_orders_user    ON orders(user_id);
CREATE INDEX idx_orders_status  ON orders(status);

-- ---------- Photos (files live in private storage; DB keeps metadata) ----------
CREATE TABLE photos (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id      UUID        NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  kind          photo_kind  NOT NULL,
  output_id     TEXT,                    -- which rule output, e.g. 'print' / 'digital'
  attempt       INT         NOT NULL DEFAULT 1,   -- increments on each re-upload
  storage_key   TEXT        NOT NULL,    -- object key in the private bucket
  format        TEXT        NOT NULL,    -- 'jpg' | 'png' | 'pdf'
  width_px      INT,
  height_px     INT,
  size_kb       INT,
  approved_by   UUID REFERENCES users(id),   -- admin override of a FAIL verdict (originals)
  approved_at   TIMESTAMPTZ,
  deleted_at    TIMESTAMPTZ,             -- set by the daily cleanup task
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_photos_order ON photos(order_id);

-- One row per check per photo. Raw values are kept so thresholds can be
-- tuned later against admin approve/reject decisions.
CREATE TABLE validation_results (
  id          BIGSERIAL PRIMARY KEY,
  photo_id    UUID        NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  check_id    TEXT        NOT NULL,      -- 'eyes_open', 'sharpness', 'head_height_pct', ...
  level       check_level NOT NULL,
  value       JSONB,                     -- number, or list like [w, h]
  threshold   JSONB,                     -- number, or range like [lo, hi]
  message     TEXT,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_validation_photo ON validation_results(photo_id);
CREATE INDEX idx_validation_check ON validation_results(check_id);

-- ---------- Jobs (the queue itself; workers claim rows with FOR UPDATE SKIP LOCKED) ----------
CREATE TABLE jobs (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id      UUID       REFERENCES orders(id) ON DELETE CASCADE,  -- NULL: e.g. verification email
  photo_id      UUID       REFERENCES photos(id) ON DELETE CASCADE,  -- the original to process
  job_type      TEXT       NOT NULL,      -- 'process_photo' | 'send_email'
  payload       JSONB,                    -- job input: email data, {"force_final": true}
  status        job_status NOT NULL DEFAULT 'queued',
  attempts      INT        NOT NULL DEFAULT 0,
  error         TEXT,                     -- last error (internal; customers see a generic message)
  result        JSONB,                    -- customer-facing report: verdict + checks
  run_after     TIMESTAMPTZ NOT NULL DEFAULT now(),  -- retry backoff: not claimed before this
  locked_until  TIMESTAMPTZ,              -- a 'processing' job past this is reclaimed (worker died)
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  started_at    TIMESTAMPTZ,
  finished_at   TIMESTAMPTZ
);
CREATE INDEX idx_jobs_status ON jobs(status, run_after);
CREATE INDEX idx_jobs_photo  ON jobs(photo_id);

-- ---------- Payments ----------
CREATE TABLE payments (
  id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id             UUID           NOT NULL REFERENCES orders(id),
  provider             TEXT           NOT NULL,          -- 'mock' | 'ziina'
  provider_payment_id  TEXT           NOT NULL,
  amount_aed           NUMERIC(10,2)  NOT NULL,
  points_redeemed      INT            NOT NULL DEFAULT 0,      -- points this checkout session used
  status               payment_status NOT NULL DEFAULT 'created',
  needs_refund         BOOLEAN        NOT NULL DEFAULT FALSE,  -- received but not applied: refund it
  is_test              BOOLEAN        NOT NULL DEFAULT TRUE,
  created_at           TIMESTAMPTZ    NOT NULL DEFAULT now(),
  updated_at           TIMESTAMPTZ    NOT NULL DEFAULT now(),
  UNIQUE (provider, provider_payment_id)
);
CREATE INDEX idx_payments_needs_refund ON payments(order_id) WHERE needs_refund;

-- Idempotency: a webhook delivered twice is stored once and processed once.
CREATE TABLE webhook_events (
  id           BIGSERIAL PRIMARY KEY,
  provider     TEXT  NOT NULL,
  event_key    TEXT  NOT NULL,           -- provider event id, or hash of payload
  payload      JSONB NOT NULL,
  processed    BOOLEAN NOT NULL DEFAULT FALSE,
  received_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (provider, event_key)
);

-- ---------- Admin review ----------
CREATE TABLE reviews (
  id          BIGSERIAL PRIMARY KEY,
  order_id    UUID            NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  photo_id    UUID            REFERENCES photos(id) ON DELETE SET NULL,
  admin_id    UUID            NOT NULL REFERENCES users(id),
  decision    review_decision NOT NULL,
  note        TEXT,                       -- shown to customer when re-upload requested
  created_at  TIMESTAMPTZ     NOT NULL DEFAULT now()
);

-- ---------- Reward points (ledger, not a single balance column) ----------
-- Balance = SUM(delta). The UNIQUE constraint stops double-earning
-- if a payment webhook arrives twice.
CREATE TABLE reward_ledger (
  id          BIGSERIAL PRIMARY KEY,
  user_id     UUID NOT NULL REFERENCES users(id),
  order_id    UUID REFERENCES orders(id),
  delta       INT  NOT NULL,              -- +earned / -redeemed
  reason      TEXT NOT NULL,              -- 'earned_on_payment' | 'redeemed' | 'refund_reversal' | 'refund_return' | 'admin_adjustment'
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (order_id, reason)
);
CREATE INDEX idx_reward_user ON reward_ledger(user_id);

-- ---------- App settings (editable in admin) ----------
-- Keys: 'prices', 'reward_rules', 'review_warn_before_release', 'download_link_days'
-- (defaults in app/services/settings_store.py; a missing row means the default).
CREATE TABLE settings (
  key         TEXT PRIMARY KEY,
  value       JSONB NOT NULL,
  updated_by  UUID REFERENCES users(id),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- Email log (Brevo) ----------
CREATE TABLE email_log (
  id           BIGSERIAL PRIMARY KEY,
  order_id     UUID REFERENCES orders(id) ON DELETE SET NULL,
  user_id      UUID REFERENCES users(id) ON DELETE SET NULL,
  to_email     TEXT NOT NULL,
  template     TEXT NOT NULL,             -- 'order_received' | 'retake_needed' | 'download_ready' | 'payment_receipt' | 'verify_email'
  subject      TEXT,
  provider_id  TEXT,
  status       TEXT NOT NULL DEFAULT 'queued',  -- queued | sent | failed
  error        TEXT,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  sent_at      TIMESTAMPTZ
);

-- ---------- Audit log (every admin action: who, what, when, before/after) ----------
CREATE TABLE audit_log (
  id           BIGSERIAL PRIMARY KEY,
  admin_id     UUID NOT NULL REFERENCES users(id),
  action       TEXT NOT NULL,             -- 'order.approve' | 'order.refund' | 'document.edit' | 'setting.edit' ...
  target_type  TEXT NOT NULL,             -- 'order' | 'document' | 'setting'
  target_id    TEXT NOT NULL,
  before       JSONB,
  after        JSONB,
  note         TEXT,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_created ON audit_log(created_at);
