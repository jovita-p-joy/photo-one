# Photo One — Passport & Visa Photo Web App

## What this is
A web app where customers capture/upload a photo, it is validated and processed to a
selected country's passport/visa rules, they pay via Ziina, and download the final photo.
Plus an admin panel. Full client spec: `docs/requirements.pdf`.
Likely client base: UAE (AED pricing, many Indian/Filipino expats, hijab-wearing customers).

## Tech stack
- Frontend: Vite + React + TypeScript + Tailwind, one HTML page per step (no router). Customer site and `/admin` in one app.
- Live camera guidance: MediaPipe Face Landmarker running IN THE BROWSER (WASM).
- Backend: FastAPI (Python 3.11+), SQLAlchemy + Alembic, PostgreSQL.
- Image engine: OpenCV, MediaPipe, rembg/BiRefNet for background removal, Pillow.
- Storage: S3-compatible (Cloudflare R2). Final photos in a PRIVATE bucket.
- Payments: Ziina (test mode). Email: Brevo transactional API.

## Folder layout
- `frontend/` — Vite multi-page React app (`e2e/` = Playwright tests)
- `backend/app/` — FastAPI (routers/, models/, services/)
- `backend/engine/` — pure image engine, NO web code; importable and testable alone
- `backend/engine/rules/` — seed country rule JSON files
- `eval/photos/` — real test photos (gitignored); `eval/run_eval.py` produces accuracy report
- `docs/` — requirements, DECISIONS.md, architecture diagram

## Core design rules (do not violate)
1. Country rules are DATA, never hardcoded. The engine takes a rule object
   (width_mm, height_mm, dpi, head_height_pct range, eye_line_pct range, bg_color,
   max_kb, min_kb, formats, glasses_allowed, notes, source_url) and works for any country.
2. Never send the unwatermarked image to the browser before payment is confirmed.
   Watermarked previews are generated server-side.
3. Payment status changes ONLY via verified Ziina webhook. Webhook handler must be idempotent.
4. Downloads use short-lived signed URLs.
5. Validation returns structured results: each check = {id, passed, value, threshold, message_for_user}.
   Never just a bare pass/fail.
6. Religious head coverings must not fail validation as long as the face (chin to forehead,
   both edges) is visible.
7. Every threshold (blur, brightness, shadow, etc.) lives in one config file so it can be
   tuned against the eval set.

## Working conventions
- Before any non-trivial feature: propose a plan and wait for approval.
- Write pytest tests for engine functions. Run tests after changes and fix failures.
- Small commits with clear messages after each working step.
- When making a design choice, add a short entry to `docs/DECISIONS.md` (what + why).
- Don't add new dependencies without saying why.
- Explain non-obvious code with brief comments — I must be able to explain all of it in review.

## Commands
- Backend: `cd backend && uvicorn app.main:app --reload`
- Tests: `cd backend && pytest`
- Frontend: `cd frontend && npm run dev` (phone: `npm run dev:phone`)
- Worker: `cd backend && python -m app.worker`
- E2E: `cd frontend && npm run e2e` (API + worker running)
- Eval: `python eval/run_eval.py`
