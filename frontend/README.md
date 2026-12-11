# Photo One — homepage (scroll film)

The Photo One website: the scroll-film homepage, the customer flow (one HTML page per step) and the admin panel.

## Run it
    npm install
    npm run dev        # open the printed localhost link
    npm run build      # production build in dist/

`npm run preview` serves the built `dist/` with the same `/api` proxy and pretty URLs (a plain
static server does neither; production uses the nginx rules in `docs/DECISIONS.md`).

Pages (each its own HTML file and React root):

| URL | What |
|---|---|
| `/` | homepage |
| `/start.html` | step 1: country, document, who, declarations, guest email → creates the order |
| `/camera.html?…&order=` | step 2: guided camera / upload → uploads with progress, waits for the check |
| `/check.html?order=` | step 3: verdict, watermarked previews, warnings / what to fix, retake or pay |
| `/pay.html?order=` | step 4: price, reward points (accounts), → payment page (mock in test mode) |
| `/orders/{id}` | order status in plain words, download buttons when ready (the emails link here) |
| `/verify-email?token=` | confirms the email (link in the welcome email) |
| `/login`, `/register`, `/account` | accounts: order history, points balance, log out |

Code: `src/api/` (client, upload, polling, messages, types), `src/flow/` (order id, links),
`src/ui/kit.tsx` (shared panels, buttons, error note), one folder per page.

## The whole flow (part 14)
Three windows (PowerShell), all from the project folder:

    # 1. API
    cd backend; .\.venv\Scripts\Activate.ps1; uvicorn app.main:app --reload
    # 2. Worker (checks photos, sends emails) — wait for "models loaded"
    cd backend; .\.venv\Scripts\Activate.ps1; python -m app.worker
    # 3. Website
    cd frontend; npm run dev            # laptop: http://localhost:5173/start.html
    cd frontend; npm run dev:phone      # phone:  https://<laptop Wi-Fi IP>:5173/start.html

With `PAYMENT_PROVIDER=mock` (the default) "Pay" opens a test page with Pay / Fail buttons.
With `EMAIL_PROVIDER=dev` emails are files in `backend\storage\emails\` (open the .html; the
verify-email and order links in them use `FRONTEND_ORIGIN`). A WARN photo waits for an admin after
payment: approve it in the admin panel (below).

## Admin panel (part 16)
With the three windows above running, open **http://localhost:5173/admin**. You need an admin
account; make one (or turn an existing account into one) in the backend folder:

    cd backend; .\.venv\Scripts\Activate.ps1; python scripts\create_admin.py you@example.com

(it asks for the password twice). Anyone who is not an admin is sent to the login page.

- **Dashboard**: orders today, waiting for review, failed photos, paid (mock); each opens its list.
- **Review**: one card per waiting order: final photos without watermark, the debug image, the
  checks. Keys: `J`/`K` next/previous, `A` approve, `R` reject (note required, `Ctrl+Enter` sends).
- **Orders**: filters, search by order id or email, order page with override (FAIL, note required)
  and mock refund.
- **Rules**: main fields or raw JSON, the API's validation errors, version history with diff and restore.
- **Settings**: prices, reward points, review-before-release, download link days.
- **Audit log**: who did what and when, with before/after.

Sections are in the URL (`/admin#/orders?status=paid`), so they can be bookmarked and shared.

## End-to-end tests
Start the API and worker with the fast final model (the tests start Vite themselves), then:

    cd backend; .\scripts\e2e_stack.ps1  # two windows: API + worker, FINAL_BG_MODEL=isnet-general-use
    cd ..\frontend
    npx playwright install chromium     # once
    npm run e2e                         # or: npm run e2e:headed  to watch

Why the fast model: after payment the worker re-makes the final files (render_final) while the
order page shows "Preparing your final photo". With the default 8-bit BiRefNet that takes 2-3 min
on a laptop; with isnet it takes seconds. The tests wait up to 4 min either way
(`e2e/helpers.ts` `waitForReady`), so a normally started API + worker also works, just slowly.
Playwright's browsers live in `F:\photo-one-models\ms-playwright` (user environment variable
`PLAYWRIGHT_BROWSERS_PATH`), not on C:.

Three tests: the happy path, a failing photo, and the admin panel (log in at `/admin`, approve a
WARN order with the `A` key, the customer's page turns ready).
They need the real face photo `backend\tests\fixtures\face_front.jpg` (not in git; or set
`E2E_PHOTO`). The first run turns it into a fake webcam video (`e2e/.fixtures/`, gitignored) and
creates a test admin `e2e-admin@example.com` in the dev database with a random password.
The API allows 10 uploads per 10 minutes per computer; after many runs, wait or restart the API.

## Camera page (step 2)
Start the API too (`cd backend && uvicorn app.main:app --reload`) to use its rules; without it
the page uses a built-in copy and shows "Using built-in rules (server offline)".

- Laptop: `npm run dev`, open http://localhost:5173/start.html
- Phone (same Wi-Fi as the laptop): `npm run dev:phone`, open `https://<laptop Wi-Fi IP>:5173/start.html`
  (`ipconfig` → "Wireless LAN adapter Wi-Fi" → IPv4; ignore VMware/Bluetooth adapters).
  The certificate is self-signed: tap "Advanced → Proceed" (Android) or "Show details → visit this
  website" (iPhone). If the phone can't connect, allow Node.js on private networks in Windows Firewall.
- Add `&debug=1` to the camera URL to see every live check's value and threshold.
- Thresholds: `src/camera/config.ts`. Checks: `src/camera/liveChecks.ts`.

`npm run dev` / `build` first run `tools/fetch-mediapipe.mjs`, which copies the MediaPipe WASM
and the face model into `public/mediapipe/` and `public/models/` (gitignored).

### Decisions (camera)
- **API through the Vite proxy** (`/api` and `/mock-pay` → http://localhost:8000): same origin, so
  no CORS change, no mixed content on HTTPS, and it works from a phone (where "localhost" is the phone).
- **Model and WASM served by us**, not a CDN: the same `face_landmarker.task` as the backend.
- **Head size = 2 × eye-to-chin**, the server's own estimate (`CROWN_K = 1.0`). The oval is the head
  at the middle of the document's `head.height_pct`, inside a crop that fills 78 % of the frame,
  so the server always has room to crop.
- **Preview shown at the camera's own shape** (no `object-fit: cover` cropping): what you see is
  what is captured, and the SVG overlay (viewBox = frame size) lines up exactly. The preview is
  mirrored (front camera) and zoomed (helper mode) with one CSS transform on video + overlay
  together; the captured photo is neither.
- **Detection on the main thread at ~15/s** with `requestVideoFrameCallback`; the `<video>` keeps
  playing on its own. A Web Worker was not worth the Safari complexity yet.
- **Portrait screens ask for 1080×1920** instead of 1920×1080: asking a portrait camera for a
  landscape shape made Chrome crop it to a square.
- **HEIC**: accepted; when the browser can't preview it (Chrome on Windows) we show a file card.
  The server reads HEIC (pillow_heif), so no 2–3 MB decoder in the page.
- **Live limits a little stricter than the server's**, so a green photo also passes the server.
- **Two capture modes, chosen on the tips card** (remembered for the visit):
  *Someone else takes it* (default, recommended) uses the back camera at its full 4:3 sensor
  (ideal 4096×3072) with the helper ~1.5 m away — less nose distortion than arm's length, and a
  sharper camera. *Selfie* is unchanged (front camera, mirrored). Only a front camera is mirrored.
- **Helper-mode guide sized for the distance**: head px ≈ 0.75 × frame long side × 23 cm / 150 cm
  (typical 26 mm-equivalent main camera), accepted 0.72–1.45× of that (≈1.05–2.1 m). Never below
  the pixels the most-enlarged output needs (`maxUpscale` 1.8; server warns at 2.0), so a
  low-resolution camera asks the helper to come closer. The *preview* is zoomed (≤2.5×) so the
  small face is visible; the captured photo is always the whole frame. Messages talk to the helper
  ("Move the phone a little to the right", "Step back a little — about 1.5 m away").
- **Light**: face brightness 80–200 (was 72–205); even light = darker/brighter face half — below
  0.60 blocks, below 0.65 a non-blocking hint; backlight = ≥15 % of the background beside/above
  the head clipped and the face ≥70 luma darker. Backlight is only a hint on its own (a clipped
  white wall looks the same) but becomes the reason given when the face is too dark.
  Hints show after ~0.5 s and hide after ~1 s, so they don't flicker.
- **Tips card before the camera**: plain light wall, face a window, no glasses, neutral face,
  someone else holds the phone. Short screens (≤720 px high) show titles only; phones held
  sideways get two columns, so "Start camera" is always on screen.
- **Upload**: "Use this photo" sends it to `POST /api/photos` (XHR, for the progress bar) and polls
  `GET /api/photos/{id}` until checked; a wrong type / too big file is refused as soon as it's picked.

## Where to change things
- All text, steps, countries, price (placeholder AED 35): `src/content.ts`
- Colours and fonts: `src/index.css` (@theme block) and the font link in `index.html`
- Film timing / card positions: `src/lib/timeline.ts`

## Re-making the film with a different photo
The 121 frames in `public/frames/` and the card images in `public/media/` are
rendered from one transparent-background portrait PNG:

    pip install numpy scipy pillow
    python3 tools/render_film.py portrait.png public

Face positions (eyes, chin, crown) are set by hand at the top of the script
(`FACE = ...`). Adjust them for a new photo, or later replace them with
MediaPipe landmarks from the real engine.
