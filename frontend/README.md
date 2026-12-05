# Photo One — homepage (scroll film)

Rebuilt from the "naiade" scroll template for Photo One.

## Run it
    npm install
    npm run dev        # open the printed localhost link
    npm run build      # production build in dist/

Or just open `dist/` with any static server (e.g. `npx serve dist`).

Pages: `index.html` (homepage), `start.html` (step 1: country & document),
`camera.html` (step 2: guided camera / upload).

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
- **API through the Vite proxy** (`/api` → http://localhost:8000): same origin, so no CORS change,
  no mixed content on HTTPS, and it works from a phone (where "localhost" is the phone).
- **Model and WASM served by us**, not a CDN: the same `face_landmarker.task` as the backend.
- **Head size = 2 × eye-to-chin**, the server's own estimate (`CROWN_K = 1.0`). The oval is the head
  at the middle of the document's `head.height_pct`, inside a crop that fills 78 % of the frame,
  so the server always has room to crop.
- **Preview shown at the camera's own shape** (no `object-fit: cover` cropping): what you see is
  what is captured, and the SVG overlay (viewBox = frame size) lines up exactly. The preview is
  mirrored with CSS; the captured photo is not.
- **Detection on the main thread at ~15/s** with `requestVideoFrameCallback`; the `<video>` keeps
  playing on its own. A Web Worker was not worth the Safari complexity yet.
- **Portrait screens ask for 1080×1920** instead of 1920×1080: asking a portrait camera for a
  landscape shape made Chrome crop it to a square.
- **HEIC**: accepted; when the browser can't preview it (Chrome on Windows) we show a file card.
  The server reads HEIC (pillow_heif), so no 2–3 MB decoder in the page.
- **Live limits a little stricter than the server's**, so a green photo also passes the server.
- **No upload yet**: "Use this photo" keeps the image in memory (part 14 sends it to `POST /api/photos`).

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
