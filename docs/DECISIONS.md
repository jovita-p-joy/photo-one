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

## 2026-12-02 — MediaPipe Face Landmarker on the server too
**What:** `backend/engine/face.py` runs the same MediaPipe Face Landmarker model the browser
uses for live guidance (`face_landmarker.task`, float16). One landmarker is created per process
and reused; up to 2 faces are detected so we can report "more than one face".
**Why:** The browser check only guides the customer: it can be skipped, fail to load, or be
tampered with, so the final verdict on a photo the customer pays for must be computed on the
server. The server needs landmarks anyway to crop to the head-size and eye-line rules. Using the
same model in both places means the live guidance and the final check agree, so a photo that
looked fine in the camera doesn't fail later for a different measurement. It gives 478 landmarks
with iris centres, 52 expression scores (blink, smile, jaw open) and a head-pose matrix in one
call, runs on CPU in about 20 ms per photo (model load about 1.3 s, once), needs no GPU and
is Apache-2.0 licensed.

## 2026-12-02 — Head roll measured from the eye line
**What:** `pose.roll` is the angle of the line between the two iris centres, measured in the
photo's pixels (positive = face rotated counter-clockwise). The roll from MediaPipe's 3-D
transformation matrix is also returned as `roll_matrix`, for comparison only.
**Why:** Passport rules say "eyes level", which is exactly the eye-line angle in the final
image, and it's the angle Part 3 rotates by to level the eyes. It comes directly from two
measured points. The matrix roll comes from fitting a 3-D model face, so errors in its yaw/pitch
estimate leak into it. On the test photo the two agree within 0.4° (eye line −2.1°, matrix
−2.5°). Rotating the photo ±15° gives eye-line roll within the ±4° test tolerance.

## 2026-12-02 — opencv-contrib-python (not headless)
**What:** We pin `opencv-contrib-python`, the OpenCV build that `mediapipe` itself depends on,
and do not install `opencv-python-headless`.
**Why:** The OpenCV packages all install into the same `cv2` folder; having two of them
installed overwrites files and breaks imports unpredictably. Using mediapipe's own dependency
gives exactly one OpenCV and a clean `pip check`. Cost: this build links against GUI libraries,
so a Linux server (or Docker image) will need the `libgl1` system package installed.

## 2026-12-03 — rembg's models via onnxruntime, without the rembg package
**What:** We download rembg's ONNX exports of BiRefNet-portrait (default, `config.BG_MODEL`)
and IS-Net general-use (for comparison) with `scripts/download_models.py`, md5-checked. We run
them with `onnxruntime` (CPU) in `engine/background.py`, using the same input normalisation
as rembg's session code. One session per model per process, created on first use.
**Why:** `rembg` requires `opencv-python-headless`, which would install a second OpenCV over
our `opencv-contrib-python` (see the entry above). The part of rembg we need is about 30 lines
(resize, normalise, run, sigmoid). We do our own cropping, clean-up and matting anyway, so we
used none of rembg's post-processing. This also avoids installing scikit-image, pooch and jsonschema.

## 2026-12-03 — isnet-general-use is the default background model
**What:** `config.BG_MODEL = "isnet-general-use"`. `birefnet-portrait` stays available
(`--model birefnet-portrait`, or change the config). Its tests are marked `slow` and run only with
`pytest -m slow`.
**Why:** On a laptop CPU (i5-1335U, 8 GB RAM), birefnet-portrait took about 2.5 min per photo
(model step 92–176 s; 18 s to load). The whole pipeline with isnet-general-use took about 4 s
(model step about 2 s). See `scripts/bench_bg.py`. BiRefNet's hair edges were visibly cleaner,
but a customer cannot wait minutes, and the test suite took 8 minutes. Revisit on the real
server hardware: the choice is one config value.

## 2026-12-03 — Background model runs on a head-and-shoulders crop, padded not squashed
**What:** We cut a box around the face (1.6 face widths on each side, 1.0 face heights above,
1.6 below; numbers in `config.py`). We shrink it so its long side is 1024 px, pad it to the
model's fixed 1024 × 1024 by repeating edge pixels, run the model, and upscale only the
1-channel mask back. Everything outside the crop is background.
**Why:** The model cost is fixed at 1024², so a smaller input region means the person fills
more of those pixels and hair edges get more detail. Upscaling one mask channel is cheap
compared with running the model at full size. Other people and objects far from the face
never reach the model at all. Padding keeps the head's proportions; rembg squashes the image
to a square instead. Risk: very big hair or a tall hat can reach the top of the crop. The
`touches_crop_top` flag reports this, and the factor is in config.

## 2026-12-03 — Keep only the face's connected region; fill only small holes
**What:** After the model, we keep only the connected foreground region that overlaps the face
landmarks most. Background pockets fully enclosed by the person are filled only if they are
smaller than 2% of the face area. The edge is then softened with a ~1 px Gaussian.
**Why:** A passport photo must show one person on a plain background. A second person, a
chair back or a poster that the model also marked as "salient" is removed without any
per-case rule. Small enclosed holes are model mistakes (a shiny forehead, an earring gap).
Large ones, such as the gap between an arm and the body, are real background and must turn
white. The removed area is reported as `removed_blob_frac`, so validation can warn
when a lot was removed.

## 2026-12-03 — Colour-spill fix only in the edge band
**What:** `estimate_foreground` runs pymatting's `estimate_foreground_ml` on the crop. Its
result replaces pixels only in a band 6 px either side of the person's outline (plus any pixel
with alpha between 0 and 1). All other pixels keep their exact original values.
**Why:** At a soft edge, such as hair, a pixel is a mix of person and old background. Pasting
it onto white leaves a coloured halo. Unmixing fixes that, but it is only needed where alpha
is fractional. Limiting it to the band means skin and clothes, which a passport office
compares against the real face, are never altered by an estimate. The band keeps the
change easy to reason about, and it is the only place the fix makes a visible difference.
