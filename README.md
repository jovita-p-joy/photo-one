# Photo One — passport & visa photos from your phone

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

A web app that turns a phone photo into a compliant passport or visa photo. The customer
picks a country and document, takes the photo with live on-screen guidance (or uploads one),
and the server checks it against that document's official rules. Where the rules allow it,
the server also replaces the background, crops and resizes. The customer sees a watermarked
preview, pays (Ziina, AED) and downloads the final photo and a print sheet. An admin panel
covers order review, rule editing, settings and an audit log.

Built for a UAE client base: AED pricing, documents that UAE residents commonly need
(UAE visa / Emirates ID, Indian passport applied from the UAE, Schengen, UK, US, Canada), and
religious head coverings that never fail as long as the face is fully visible.

## Demo site (no server)

**Live demo:** *(link added after the Vercel deploy)*. The whole customer website (homepage,
start page, camera) is built as a static site with no server, so it can be hosted for free.
Pick a document, take a photo with the live camera guide (or upload one), and get a
**studio portrait on white** (3:4, head about 40–45 % of the height, shoulders and upper chest
visible), plus a **4×6 in print sheet** with cut marks.

- **Same pages, same design, same code.** It's `npm run build:demo` of this frontend with
  `VITE_DEMO=true`, which changes three things:
  - the camera page makes the photo in the browser instead of uploading it (`src/try`);
  - no API calls are made;
  - pages that need the server (payment, account, login, orders, admin) say "Available in the
    full version".
  The rules are the real `backend/engine/rules/*.json`, bundled at build time.
- **Runs entirely in the browser.** MediaPipe finds the face and cuts the person out
  (multiclass selfie model, with a hair class), and canvas code does the framing and light
  finish. The photo is never uploaded. Every page's Content-Security-Policy
  (`connect-src 'self'`) makes sure of that.
- **Not the full system.** There are no per-document checks against official rules, no
  payments and no admin. A banner on every page says it's a demo, **not for official
  applications**, and links here.

```powershell
cd frontend
npm run build:demo      # -> frontend\dist-demo (static site, ~40 MB with models and the homepage film)
npm run preview:demo    # http://localhost:4173/  (/try redirects to /start)
npm run dev:demo        # HTTPS on your Wi-Fi IP, for testing on a phone
```

Deploy: Vercel, project root `frontend/`. Settings come from `frontend/vercel.json`.
Details are in [`docs/DECISIONS.md`](docs/DECISIONS.md) under "Browser-only demo".

## Screenshots

> Placeholders. Add images to `docs/screenshots/` and they show up here. Use the
> generated model from the landing page or test data, **never a real customer's face**.

| Landing page | Live camera guidance | Check result | Admin review |
|---|---|---|---|
| ![Landing](docs/screenshots/landing.png) | ![Camera](docs/screenshots/camera.png) | ![Check](docs/screenshots/check.png) | ![Admin](docs/screenshots/admin.png) |

## Architecture

```
 Browser (Vite + React, one HTML page per step)              Admin panel (/admin)
 ┌───────────────────────────────────────────────┐          ┌────────────────────┐
 │ start → camera → check → pay → order page     │          │ review, orders,    │
 │ MediaPipe Face Landmarker (WASM) live guidance│          │ rules, settings,   │
 └───────────────┬───────────────────────────────┘          │ audit log          │
                 │ /api (JSON, uploads)                      └─────────┬──────────┘
                 ▼                                                     ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ FastAPI (backend/app)   auth (JWT, argon2id) · orders · photos · payments    │
 │                         rules · admin · signed short-lived download URLs     │
 └───────┬──────────────────────────┬───────────────────────────┬──────────────┘
         │ jobs table (Postgres)    │ verified Ziina webhook     │ files
         ▼                          │ (idempotent)               ▼
 ┌──────────────────────┐           │                  ┌─────────────────────────┐
 │ Worker (app.worker)  │◄──────────┘                  │ Private file storage    │
 │ child process per job│  process_photo, render_final │ (local disk; R2 planned)│
 └──────────┬───────────┘                              └─────────────────────────┘
            ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ Image engine (backend/engine): pure Python, no web code                      │
 │ face & landmarks → quality checks → background removal (BiRefNet / IS-Net,   │
 │ ONNX) → crop to the rule → finish (tone, edge) → verify → export + sheet     │
 │ Country rules are DATA: backend/engine/rules/*.json                          │
 └─────────────────────────────────────────────────────────────────────────────┘
```

Design rules the code keeps to:

- **Rules are data.** One engine serves every document. A rule gives the size in mm, dpi,
  head-height and eye-line ranges, background, file size limits and formats, and its source
  URL. Admins can edit rules, and every edit is versioned. Each order records the rule
  version it was made with.
- **No unwatermarked image before payment.** Previews are made and watermarked on the
  server. Final files are private and only reachable through short-lived signed URLs.
- **Payment status changes only through a verified webhook**, and the handler is idempotent.
- **Structured validation.** Every check returns `{id, passed, value, threshold, message_for_user}`,
  never a bare pass/fail.
- **All thresholds live in one file** (`backend/engine/config.py`), tuned against the eval set.

Every design choice and its reason: [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Tech stack

| Area | Tools |
|---|---|
| Frontend | Vite, React 19, TypeScript, Tailwind CSS 4, MediaPipe Tasks Vision (WASM), Playwright (e2e) |
| Backend | FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16, pydantic-settings, PyJWT, argon2 |
| Image engine | MediaPipe Face Landmarker, OpenCV, ONNX Runtime (BiRefNet portrait / IS-Net background removal), pymatting, Pillow, pillow-heif |
| Infrastructure | Private file storage behind a small interface (local disk now; Cloudflare R2 planned), Ziina payments (test mode; a mock provider for development), Brevo transactional email |
| CI | GitHub Actions: backend pytest with a Postgres service, frontend type-check and build |

## Repository layout

```
backend/
  app/            FastAPI app: routers/, services/, payments/, emails/, worker.py
  engine/         image engine (no web code), config.py = every threshold
  engine/rules/   country / document rule files (JSON)
  alembic/, db/   migrations, schema.sql
  scripts/        model download, admin creation, eval and quality reports, demo scripts
  tests/          pytest (engine, API, worker, flow)
frontend/         website, customer flow, admin panel; e2e/ = Playwright tests
docs/             DECISIONS.md
```

## How to run (development)

Needs Python 3.12, Node 22 and PostgreSQL 16. The commands are for PowerShell on Windows,
which is what this was developed on. The steps are the same elsewhere (use
`source .venv/bin/activate`). Full details: [`backend/README.md`](backend/README.md) and
[`frontend/README.md`](frontend/README.md).

```powershell
# Backend
cd backend
py -3.12 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # set DATABASE_URL, JWT_SECRET, SIGNING_SECRET
python scripts\download_models.py # face model + background models (large, gitignored)
python scripts\create_db.py
alembic upgrade head
uvicorn app.main:app --reload     # window 1: API on http://127.0.0.1:8000
python -m app.worker              # window 2: worker (wait for "models loaded")
python scripts\create_admin.py you@example.com   # optional: an admin account

# Frontend (window 3)
cd frontend
npm install
npm run dev                       # http://localhost:5173/start.html, admin at /admin
npm run dev:phone                 # HTTPS on your Wi-Fi IP, so a phone's camera works
```

By default, payments use a **mock provider** (a test page with Pay / Fail buttons) and
emails are written as HTML files to `backend/storage/emails/`. Nothing is charged or sent.

To show it to someone else, `backend\scripts\demo_up.ps1` builds the site and starts the
API, worker and site behind a temporary Cloudflare quick tunnel. With `-Studio` it runs a
demo-only studio portrait look, which is not valid for official documents.

## Admin panel

The admin panel is part of the same site, at **`/admin`** (in development
`http://localhost:5173/admin`). There is also a small *Staff login* link in the website
footer. Only accounts with the admin role get in; anyone else is sent to the login page.

| Section | What it does |
|---|---|
| **Dashboard** | Today at a glance: orders today, photos waiting for review, failed photos waiting for a retake, and payments today (plus the all-time total). Each card opens the matching list. |
| **Review** | The queue of photos waiting for a human check, with keyboard shortcuts: <kbd>J</kbd>/<kbd>K</kbd> next/previous, <kbd>A</kbd> approve, <kbd>R</kbd> reject, <kbd>Ctrl</kbd>+<kbd>Enter</kbd> send the note to the customer. |
| **Orders** | Search and filter by status, verdict, document and date; open an order to see its photos, checks, payment and history. |
| **Rules** | Edit a country's document rules (size, head height, background, outputs…). Each save is a new version; any older version can be compared with the current one and restored. |
| **Settings** | Price per document (AED), reward points, review before release, and how long download links stay valid. |
| **Audit log** | Who changed or approved what, and when. |

**Creating an admin.** Run from `backend\`. The script creates the account, or makes an
existing account an admin:

```powershell
python scripts\create_admin.py admin@example.com
```

The password is typed at a hidden prompt, twice. It is never passed on the command line,
printed or logged; only its hash is stored. Then log in at `/login` and open `/admin`.

## How to test

```powershell
cd backend; pytest               # fast suite (slow tests are excluded by pytest.ini)
cd backend; pytest -m slow       # slow: the large BiRefNet model, ~2.5 min per photo
cd frontend; npm run lint        # TypeScript type-check
cd frontend; npm run e2e         # Playwright: happy path, failing photo, admin review
                                 # (needs API + worker running: backend\scripts\e2e_stack.ps1)
```

The tests use their own database (`<your db>_test`), created and migrated automatically.
Tests that need the models or a real face photo **skip with a reason** when those are
missing. Real face photos are never committed (privacy): see
[`backend/tests/fixtures/README.md`](backend/tests/fixtures/README.md). CI therefore runs
the engine-only, API, worker and database tests (327 pass, 124 skip on a clean checkout).

## Accuracy

`python backend/scripts/accuracy_report.py` runs every labelled photo through two documents,
one that allows edits (Schengen visa) and one that doesn't (US passport). It compares each
verdict, and the exact set of failed checks, with hand-written labels. Latest run
(2026-12-09):

| Metric | Result |
|---|---|
| Verdicts correct | **44 / 44** (22 photos × 2 documents) |
| Good photos wrongly rejected | **0** of 10 that should pass |
| Defects missed (checks that should have failed) | **0** |
| Average processing time | **3.4 s per photo** (analysis 2.3 s + both documents 1.1 s, laptop CPU, preview model) |

The eval set is small: 6 real photos (good, busy background, eyes closed, eyes half closed,
tilted with a smile, low resolution on a dark wall) plus 16 synthetic variants (dark,
overexposed, blurred, side-lit, rotated, …). Labels come from what was done to each photo,
never from running the checks. The report weights a wrongly rejected good photo 3 : 1
against a missed defect, because telling a paying customer to retake a good photo costs more.
The photos are not in the repository (they are real faces), so the numbers can't be
reproduced from a clone without your own labelled set (`backend/eval/labels.csv` format).

## Status

Portfolio project built for a client brief. Payments run in Ziina **test mode**. Document
rules come from official sources (each rule file lists its `sources`), and some are marked
*to confirm* until checked against the latest official guidance.
