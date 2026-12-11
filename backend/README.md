# Photo One — Backend

FastAPI + PostgreSQL 16. All commands below are **PowerShell**, run from `backend\`.

```powershell
cd backend   # from the repo root (e.g. F:\Portfolio\photo-one)
```

## 1. Create and activate the virtual environment (Python 3.12)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Your prompt should now start with `(.venv)`.

### Fix: "running scripts is disabled on this system"

PowerShell blocks `Activate.ps1` by default. Allow local scripts for your user (one-time):

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

Or allow it only for the current PowerShell window:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Then run `.\.venv\Scripts\Activate.ps1` again.

## 2. Install requirements

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Short on space on C:? `pip install --no-cache-dir -r requirements.txt` keeps pip's download
cache (several hundred MB, in your user folder) off C:. The models are not in a user cache:
`scripts\download_models.py` puts them in `engine\models\` (gitignored), inside the project.

## 3. Configure `.env`

```powershell
Copy-Item .env.example .env
notepad .env
```

- `DATABASE_URL`: replace `CHANGE_ME` with your postgres password. If it contains special
  characters (`@ : / # %` …), URL-encode them (e.g. `@` → `%40`).
- `JWT_SECRET` and `SIGNING_SECRET`: two **different** random values. Make each with
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- `ENVIRONMENT=development` on your laptop.
- `PAYMENT_PROVIDER=mock` and `EMAIL_PROVIDER=dev` (the defaults): payments go through our own
  test page, emails are written to `storage\emails\` as HTML files. See sections 6 and 9.
- Prices, reward points and the review policy are **not** in `.env`: they are in the
  `settings` table, edited through the admin API (defaults in `app\services\settings_store.py`).

`.env` is gitignored; never commit it. Every other limit (upload size, rate limits, job
timeout, URL expiry…) has a default in `app\config.py` and can be overridden here.
With `ENVIRONMENT=development` uploads are limited to `DEV_UPLOAD_RATE` (default 200) per 10
minutes instead of 10, so trying photos again and again does not lock you out; `0` = the
production limits in development too.

## 4. Create the database and its tables

```powershell
python scripts\create_db.py
alembic upgrade head
```

`create_db.py` prints `Database "photo_one" created.` the first time and `already exists.`
after that. `alembic upgrade head` creates/updates the tables (`db\schema.sql` is the same
schema in plain SQL). Run it again after pulling new code (new migrations).

Start again from an empty development database (all orders, users and local order files
gone; it asks first):

```powershell
.\scripts\reset_dev_db.ps1                               # drop + create + migrate
.\scripts\reset_dev_db.ps1 -AdminEmail admin@example.com # ... and create an admin
.\scripts\reset_dev_db.ps1 -KeepFiles                    # keep storage\orders and storage\emails
```

It refuses unless `ENVIRONMENT=development` and the database is on this machine.

## 5. Run the API and the worker (two PowerShell windows)

```powershell
# window 1: the API
uvicorn app.main:app --reload
```

```powershell
# window 2: the worker (processes uploaded photos and sends emails). Ctrl+C to stop.
python -m app.worker
```

The worker does not reload on code changes: restart it after pulling new code.
One worker per job type is possible too: `python -m app.worker --only send_email`.

Previews and checks use the fast model (isnet). After payment (or admin approval) a
`render_final` job makes the final files again with the 8-bit BiRefNet (~1-2 min on a CPU, a
few GB of RAM); if that fails (error, out of memory, timeout) the isnet files are released
instead. `FINAL_BG_MODEL=` (empty) skips the re-render: the isnet files are final. Run a second worker for it so photo checks never wait behind it:
`python -m app.worker --only render_final`. `FINAL_BG_MODEL=isnet-general-use` runs that same
job path in seconds (used by the e2e tests). Set it the same for the API and the worker.

At start-up the worker looks for paid orders stuck on "Preparing your final photo" with no
job left to finish them (e.g. after a crash or a full disk) and logs
`order ... was paid but stuck waiting for its final files: requeued | released`.

Check the API: `Invoke-RestMethod http://127.0.0.1:8000/health` should show `status : ok` and
`database : ok`. Interactive API docs: http://127.0.0.1:8000/docs

Wait for the worker to print `models loaded` (the face and background models load once).

## 6. Try an upload

With both running, in a third window:

```powershell
.\scripts\try_upload.ps1 -Photo tests\fixtures\face_front.jpg
```

It creates a guest order, uploads the photo, waits for the worker, prints the check report,
saves the watermarked previews to `storage\try\`, starts checkout and prints the **mock
payment page** URL. Open it in a browser and click **Pay** (or **Fail**): the page sends a
signed webhook, exactly like the real provider will. Or let the script click Pay for you:

```powershell
.\scripts\try_upload.ps1 -Photo tests\fixtures\face_front.jpg -Pay
```

After payment a **pass** photo is released as soon as the worker's `render_final` job has made
the final files (section 5; finals saved to `storage\try\final_*`).
A **warn** photo waits in the admin review queue (section 7): approve it, then list the files.
A **fail** photo cannot be paid for: checkout answers with the messages to fix.
Other documents: `-Country GB -Document gb-passport` (slugs: `GET /api/countries`).
If PowerShell refuses to run the script, see "running scripts is disabled" above.

## 7. Create an admin

```powershell
python scripts\create_admin.py admin@example.com
```

It asks for the password twice at a hidden prompt (never on the command line).
Logging out (`POST /api/auth/logout`) signs that account out on every device: each session
token carries `users.token_version` and logout adds 1 to it.

The quickest way to review orders from PowerShell:

```powershell
.\scripts\try_admin.ps1                                           # asks email + password (hidden), lists the review queue
.\scripts\try_admin.ps1 -Approve <order_id> -Note "Looks fine"   # approves one order, then lists again
```

Log in with it (`POST /api/auth/login`) and use the admin endpoints below, e.g. in
http://127.0.0.1:8000/docs (same browser: the session cookie is used) or with curl:

```powershell
'{"email":"admin@example.com","password":"..."}' | Set-Content -Encoding ascii login.json
curl.exe -s -c admin.txt -X POST http://127.0.0.1:8000/api/auth/login -H "Content-Type: application/json" --data-binary "@login.json"
curl.exe -s -b admin.txt http://127.0.0.1:8000/api/admin/review-queue
'{"note":"ok"}' | Set-Content -Encoding ascii note.json
curl.exe -s -b admin.txt -X POST http://127.0.0.1:8000/api/admin/orders/<order_id>/approve -H "Content-Type: application/json" --data-binary "@note.json"
```

## 8. Run the tests

```powershell
pytest
```

Database tests use a separate database, `photo_one_test`, created and migrated automatically:
your real data is never touched. They need Postgres running. `tests\test_flow.py` (the full
flow with the real engine) needs `tests\fixtures\face_front.jpg` and the models.

## 9. Emails

With `EMAIL_PROVIDER=dev` the worker writes every email to `storage\emails\` as
`<time>_<template>_<id>.html` (open it in a browser) and `.txt`. Every email is also a row in
`email_log` (queued → sent / failed, with the error). Templates: `app\emails\templates\`.
Sending goes through the jobs queue, so a failed send is retried (3 attempts).

Links in emails point to the frontend: `/orders/{id}` (retake, order received) and
`/verify-email?token=...` (the page should POST the token to `/api/auth/verify-email`).
The "ready to download" link points to this API: `/api/orders/{id}/download?exp&sig`.

## 10. Quality reports (real photos, gitignored)

```powershell
python scripts\accuracy_report.py      # -> eval\report.html: verdicts vs eval\labels.csv, plus edge quality
python scripts\edge_debug.py --tag after                                  # background edges, isnet
python scripts\edge_debug.py --tag after --models birefnet-portrait-int8  # same, final model (~2 min/photo)
python scripts\finish_debug.py         # studio finish before / after (reuses the masks above, no model run)
python scripts\quality_gallery.py      # -> eval\quality.html: before / isnet / 8-bit BiRefNet + finish columns
```

The studio finish (`engine\finish.py`, settings `FINISH_*` in `engine\config.py`) runs only for
documents that allow edits (AE, EU, IN). `FINISH_ENABLED = False` turns it off.

**Demo studio mode** (`engine\portrait.py`, `engine\studio.py`, settings `STUDIO_*`):
`DEMO_STUDIO=true` (or `.\scripts\demo_up.ps1 -Studio`) turns every photo into a retouched studio
portrait: head ~40-45 % of the height down to mid-chest (35:45), GFPGAN face restore and
Real-ESRGAN upscale (ONNX, CPU; `python scripts\download_models.py --studio`), frequency-
separation skin retouch, a colour look (`STUDIO_LOOK`: natural / bright / warm) and a generated
soft studio wall. Passport rules are ignored. For demos only: not valid for official documents.
`python scripts\studio_lab.py` writes `eval\studio_lab\index.html` (original and the three looks,
timing per step).

`report.html`: the goal is **0 good photos rejected**. Its edge-quality column (halo / holes /
old-wall pixels, `engine\edge_quality.py`) is a metric only: no verdict depends on it.
`quality.html`: zoomed crops of the hair top and shoulders on the target colour and on a dark
probe colour (a light glow is invisible on white). The "before" column comes from an
`edge_debug.py --tag before` run made on the commit before the edge fixes (kept in
`eval\edge_debug\before\`). Everything under `eval\` that shows a face is gitignored.

## API overview

| Endpoint | Who | What |
|---|---|---|
| `POST /api/auth/register` · `login` · `logout`, `GET /api/auth/me` | anyone | session = httpOnly cookie |
| `POST /api/orders` | anyone (guests send `email`) | `{country_code, document_slug, subject: adult\|child\|infant, declarations, email?}` |
| `GET /api/orders` | accounts | order history |
| `GET /api/orders/{id}` | owner / admin | order + `latest_photo_id` |
| `POST /api/photos` | owner | multipart `order_id` + `file` (JPEG/PNG/HEIC) → 202 `{photo_id}` |
| `GET /api/photos/{id}` | owner / admin | poll: `job.status` queued/processing/done/failed, then `report` |
| `GET /api/orders/{id}/files` | owner / admin | signed URLs: previews always, finals once paid **and released** |
| `GET /api/files/{id}?exp&sig` | holder of a signed URL | the file (expires in 5 min) |
| `POST /api/orders/{id}/checkout` | owner | `{points?}` → `{redirect_url, amount_due_aed, points_redeemed}`; 409 `{code: photo_failed, messages}` if the verdict is fail |
| `POST /api/payments/webhook/{provider}` | the payment provider | signed; idempotent; the ONLY way an order becomes paid |
| `GET /mock-pay/{session}` | anyone (mock provider only) | test payment page with Pay / Fail |
| `GET /api/orders/{id}/download?exp&sig` | link in the email (valid N days) | page of fresh 5-minute file links |
| `GET /api/me/points` | accounts | `{balance, history}` |
| `POST /api/auth/verify-email` · `verify-email/resend` | anyone with the token · accounts | confirms the email, links earlier guest orders |
| `GET /api/documents/{slug}` | anyone | the rule + `price_aed` |

Admin (role `admin` only; everything is in the audit log):

| Endpoint | What |
|---|---|
| `GET /api/admin/review-queue` | paid WARN orders waiting for review, and orders with a payment flagged `needs_refund` |
| `GET /api/admin/stats?tz_offset_min` | dashboard: orders today, waiting for review, failed photos, paid today / all time; "today" is the admin's local day |
| `GET /api/admin/orders?status&document&verdict&date_from&date_to&needs_refund&q&tz_offset_min&limit&offset` | orders list; `q` = part of the email or the start of the order id; dates are local days with `tz_offset_min` (UTC without) |
| `GET /api/admin/orders/{id}` | detail: checks, report, debug image, all files, payments, reviews, points, emails |
| `GET /api/admin/files/{photo_id}` | any stored file (debug overlay, original, unreleased finals) |
| `POST /api/admin/orders/{id}/approve` `{note}` | release a reviewed order, or override a FAIL that has outputs (note required) |
| `POST /api/admin/orders/{id}/reject` `{note}` | ask for a retake (email with the checks + note) |
| `POST /api/admin/orders/{id}/refund` `{note}` | mock refund: files withdrawn, points reversed |
| `POST /api/admin/payments/{payment_id}/refund` `{note}` | refund an extra payment flagged `needs_refund` (order untouched) |
| `GET /api/admin/documents` · `GET`/`PUT /api/admin/documents/{slug}` | rules: list, view with versions, edit `{rule, change_note}` |
| `POST /api/admin/documents/{slug}/restore` `{version, change_note?}` | an old version's rule saved as a NEW version (validated again) |
| `GET /api/admin/settings` · `PUT /api/admin/settings/{key}` `{value}` | `prices`, `reward_rules`, `review_warn_before_release`, `download_link_days` |
| `GET /api/admin/audit?target_type&target_id` | who did what, when, before/after |

Files live in `backend\storage\` (gitignored, private): nothing there is served directly.