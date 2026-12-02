# Photo One — homepage (scroll film)

Rebuilt from the "naiade" scroll template for Photo One.

## Run it
    npm install
    npm run dev        # open the printed localhost link
    npm run build      # production build in dist/

Or just open `dist/` with any static server (e.g. `npx serve dist`).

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
