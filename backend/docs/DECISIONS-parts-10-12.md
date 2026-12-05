# Decisions for parts 10–12 (to be appended to docs/DECISIONS.md)

Written here because parts 10–12 were limited to `backend\`. Same format as `docs\DECISIONS.md`:
move these entries to the end of that file.

## 2026-12-05 — A FAIL verdict cannot be paid for; only an admin can override it (part 10)
**What:** `POST /api/orders/{id}/checkout` is allowed only when the latest photo's verdict is
pass or warn, or when an admin approved a failed photo. A fail returns 409
`{code: "photo_failed", message, messages}` with the same check messages the customer saw.
An admin can override a fail only if the engine made outputs (status "preview"). The override
needs a written note, is stored on the photo (`approved_by`, `approved_at`) and in the audit
log, and re-runs the photo with `force_final` to make the final files. A fail without outputs
(status "none": no face, crop refused) can only be rejected.
**Why:** A customer who pays for a photo the embassy will refuse loses money and trust, and
the refund costs us too. Blocking at checkout is cheaper than refunding afterwards. The engine
is sometimes wrong, though (a fold of a hijab read as a shadow), so a person can take
responsibility for an exception. The note and audit row make that accountable. With no
outputs there is nothing to approve. Customers can never override: the gate is checked on
the server, and the order's verdict is written only by the worker.

## 2026-12-05 — Paid WARN orders wait for review before release (part 12)
**What:** On payment, a pass (or admin-approved fail) is released at once: `status = paid`,
`released_at` set, download email sent. A warn goes to `needs_review` when the setting
`review_warn_before_release` is true (the default). An admin approves (release) or rejects
(retake email with the checks and a note; the order stays paid, and the next photo goes
straight to release or review without a second payment). Final files are served only when
`status == paid AND released_at IS NOT NULL`, checked both when URLs are issued and at
download.
**Why:** A warning means "probably fine, but not certain" (a slight smile, borderline light).
The customer can still pay, so the sale isn't lost. A person looks before the file reaches
an embassy, and that is cheaper than a rejected application. Pass photos need no human, so
most orders stay instant. The policy is a setting so it can be switched off once the eval
set shows warnings are reliable.

## 2026-12-05 — Reward points rules (part 10)
**What:** Registered users only. A ledger (`reward_ledger`), balance = sum of deltas.
- Earn: `floor(amount actually paid x earn_per_aed)` when the verified webhook confirms the
  payment (not at checkout). Default 1 point per AED.
- Redeem: chosen at checkout, at most `max_redeem_pct` of the price (default 50%), at
  `point_value_aed` each (default 0.10 AED). The points are only held (`orders.points_redeemed`
  on a pending order) and deducted when the payment succeeds. Available = balance − points
  held by the user's other pending orders, read under a row lock on the user.
- Refund: `refund_reversal` takes back what was earned; `refund_return` gives back what was
  redeemed. The balance may go negative if earned points were already spent; then nothing
  can be redeemed until it is positive again.
- Guests earn nothing. Guest orders linked by email verification get no points afterwards.
- UNIQUE `(order_id, reason)`: each entry happens once per order.
**Why:** Earning on the amount paid (not the price) avoids earning points on points. Holding
instead of deducting at checkout means an abandoned or failed payment needs no clean-up, while
the hold stops the same points being spent on two checkouts at once. The cap keeps every
payment above zero, so every order goes through the provider and the same webhook path.
Allowing a negative balance is simpler and more honest than blocking a refund or
partly reversing it.

## 2026-12-05 — Payment provider interface; mock provider with an in-process signed webhook (part 10)
**What:** `PaymentProvider`: `create_checkout(order, amount) -> {session_id, redirect_url}`,
`verify_webhook(headers, raw_body) -> PaymentEvent`, `refund(payment)`. `MockProvider` serves
`/mock-pay/{session}` with Pay / Fail buttons. A click builds a webhook body, signs it
(HMAC-SHA256 with a key derived from `SIGNING_SECRET`) and passes it to the same
`process_webhook()` as `POST /api/payments/webhook/{provider}`. `ZiinaProvider` is a stub that
reads its keys from `.env` and refuses to run until we have them.
The webhook: verify the signature over the raw bytes; insert into `webhook_events` with
ON CONFLICT DO NOTHING (a duplicate returns 200 `duplicate` and does nothing); lock payment
and order; require the amount (in fils) and currency to equal the payment and the order's
`amount_due_aed` (else 400, event kept unprocessed); apply only `pending_payment -> paid /
needs_review / payment_failed` on a pending payment, and record and ignore anything else. A new
checkout cancels the order's earlier pending payment, so a late webhook for it is ignored.
**Why:** Rule 3: the order becomes paid only through a verified webhook. The mock exercises
exactly that code, so switching to Ziina means writing one class. In-process rather than an
HTTP call to ourselves, because a single `uvicorn --reload` worker would wait for its own
response. A mismatched amount is refused rather than accepted, because a wrong amount means
a bug or tampering.

## 2026-12-05 — Prices in the settings table (part 10)
**What:** `document_rules.price_aed` was dropped; prices are the setting `prices`
(`{default, by_document: {slug: price}}`, placeholder 35.00 AED), editable at
`PUT /api/admin/settings/prices`. The price is copied onto the order when it is created.
Other business settings: `reward_rules`, `review_warn_before_release`, `download_link_days`,
each validated by a pydantic type. A missing row means the default in code.
**Why:** One place for things the business changes, with the same validation and audit trail.
Two price sources would drift. Copying the price onto the order means a later price change
never changes what a customer already saw.

## 2026-12-05 — Admin rule edits: validated, versioned, and they win over the files (part 12)
**What:** `PUT /api/admin/documents/{slug}` validates with the engine's strict `Document`
model (422 with field paths), refuses a slug change or a no-op, bumps `current_version`, adds
a `document_rule_versions` row (who, note) and an audit row with the changed keys before and
after, then refreshes the in-memory rules. An admin-edited row (`updated_by` set) is no longer
overwritten by `sync_rules` at start-up (a warning is logged if the file differs), and
start-up loads the database version into the cache.
**Why:** Rules are data (CLAUDE.md rule 1), so the admin must be able to fix them without a
deploy. Versions keep old orders reproducible: the worker uses the order's own version. If
files still overwrote edits, a restart would silently undo them. Other API processes pick up
an edit at their next start; the worker always reads from the database.

## 2026-12-05 — Emails through the jobs queue; dev emails as files (part 11)
**What:** `queue_*()` writes an `email_log` row and a `send_email` job in the same transaction
as the change it announces. The worker renders the email (string.Template; values
HTML-escaped) and sends it with retries and backoff. The log ends `sent` or `failed` with the
error. `EMAIL_PROVIDER=dev` writes HTML and text files to `storage\emails\`; `brevo` calls
Brevo's API with httpx (already a dependency). The download email links to a page valid
`download_link_days` that hands out fresh 5-minute file URLs. Email verification: a JWT with
`purpose=verify_email` (refused as a session, and vice versa); confirming moves the guest
orders with that email to the account. `python -m app.worker --only send_email` can run a
separate email worker.
**Why:** Sending inside a request would slow it down and lose the email when the provider is
down. Sending in the same transaction could email about a change that then rolled back.
Files make every email easy to look at during development. No jinja2 for five simple
templates. Long-lived links point to a page, not a file, so file URLs stay short-lived
(rule 4). Guest orders are linked only after the email is proven, because anyone can type
any email.

## 2026-12-05 — Schema changes for parts 10–12
**What:** Migration `0002`: `users.email_verified_at`; `orders.verdict`, `orders.released_at`;
`photos.approved_by/approved_at`; enum values `order_status.refunded`, `photo_kind.debug` (the
check overlay the worker now saves for admins); `jobs.order_id` nullable + `jobs.payload`;
`email_log.user_id/subject/error/sent_at`; new `audit_log` (admin, action, target, before,
after, note); `document_rules.price_aed` dropped (all values were 0).
**Why:** The checkout gate and the admin list need the verdict on the order; release is a
separate fact from payment; emails like verification belong to no order; every admin action
must be traceable.
