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
**Update 2026-12-03 (part 3b), isnet only, same laptop, 4 photos:** mean 3.05 s per photo
(was 3.70 s): model 1.92 s, cleanup 0.43 s (now includes edge refinement), colour-spill
0.33 s (was 0.8–1.1 s, plus ~10 s on the first photo of a process). Model load 4.8 s once
per process, now including the pymatting warm-up. Head-top confidence on the tilted photo
0.51 → 0.75; the others unchanged (0.73–0.93).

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
**Update 2026-12-03 (part 3b) — speed:** The step looked like it took 6.9 s. Timing two calls in
one process showed that ~3–4 s of it is importing pymatting: numba loads pymatting's compiled
functions from its on-disk cache (they are already `cache=True`; the 1st and 2nd call take
the same time, so nothing is recompiled). The call itself took 0.4–0.6 s. Fixes: (1)
`warm_up_foreground()` runs when the background model loads, so the one-off cost is part of
start-up, not of a customer's photo. (2) pymatting runs only on the bounding box of the band
plus 16 px, in float32, and is shrunk to at most 1024 px if the box is larger. Only the
colour estimate is shrunk; alpha keeps full resolution. Result: ~0.3 s on the first and the
second call.

## 2026-12-03 — Solid mask interior
**What:** Two rules in `clean_mask`. (1) An enclosed below-0.5 patch is filled if it is small
(as before) **or** if the model's mean alpha in it is at least 0.15, whatever its size.
(2) Every pixel more than 6 px (`INTERIOR_SOLID_PX`) inside the final outline gets alpha 1
(OpenCV distance transform).
**Why:** IS-Net left see-through patches on the neck and chest (alpha 0.3–0.9). On a white
background they show as a washed-out body. A person is opaque, so only the outer edge band
may be soft. Rule (1) catches a faint patch too big for the small-hole rule, while a real
arm-to-body gap (alpha ≈ 0) stays background. The outline is taken *after* edge refinement,
because refinement can move it a few px and the customer sees that final outline. Side
effect: the edge band for the colour-spill fix shrank from ~35 % of the crop to ~2 %.

## 2026-12-03 — Hair edge: guided filter on brightness, plus a halo rule
**What:** `refine_edge` changes alpha only in the 6 px edge band, in two steps.
(1) OpenCV's guided filter (`cv2.ximgproc`, already installed with opencv-contrib), with the
photo's **brightness** as guide, radius 4, eps 1e-3. Its result is blended in by
`var / (var + eps)` of the local brightness, so it only acts where the photo shows an edge.
(2) Halo rule: for bright edge pixels (brightness ramp 0.70 → 0.80), estimate the nearby
background colour B and person colour F, and project the pixel onto the line B→F:
`alpha = (I−B)·(F−B)/|F−B|²`. Alpha may only go **down**, and never inside the face landmark
hull.
**Why:** The model's edge is a smooth blob, so hair strands are lost. A light wall or a
ceiling light behind the hair leaves a bright fringe. Measured details behind the choices:
- OpenCV's 3-channel guided filter returned the blur unchanged at eps ≤ 1e-3 when the
  colours in a window lie on one line, which hair over a wall does (numerically unstable
  3×3 solve). The 1-channel version matched a NumPy reference exactly.
- Without the `var/(var+eps)` blend, on a wall in shadow (as dark as the hair) the filter
  only smeared the edge outwards. That was visible as a dark fringe.
- On a synthetic strand test (true alpha with 1 px strands, model alpha = that blurred),
  the guided filter alone barely helps: the strands are gone from the model's alpha, and a
  guided filter cannot invent correlation that is not there. The halo rule does the work
  there: the wall between strands → alpha 0, the strands stay.
- A hard brightness threshold left salt-and-pepper holes in an off-white wall, hence the
  ramp. Person colour F is taken only from well inside the person, because the model
  sometimes labels a strip of wall as person.
- The face hull is protected so that light skin at the cheek edge can never be thinned:
  rule 6 needs the whole face edge visible.
Known limit: where the model labels a strip of wall more than ~6 px wide as person, the
interior rule keeps it (classroom photo, upper-left of the hair). A better model
(BiRefNet) or a wider band would be needed. Cost: ~0.2 s per photo (on the band's box,
local colours at ¼ size).

## 2026-12-03 — Crown estimate and head-top confidence in the face's own frame
**What:** `face_axes` gives the eye midpoint, an "up" vector perpendicular to the eye line
(the same line the roll angle is measured from), and eye-to-chin distance d along that up
direction. Crown = eyes + K·d·up, converted to image (x, y). For the confidence, the hair top
is also measured in the face's frame: the mask is rotated upright around the eyes and the
same row rule is applied. Then `|hair height − K·d| / d` is compared.
**Why:** For a pure roll the old `eye_y − K·(chin_y − eye_y)` gives the same crown *y*, but
two things did depend on tilt: the divisor (`d·cos θ` instead of `d`), and comparing an
axis-based crown with the image-topmost hair row. A tilted head's topmost image point lies
higher than its top along the face axis. On the tilted eval photo (roll 14°), hair height
was 1.20 d measured in image rows but 1.13 d along the axis, like the upright photos
(1.04–1.14). Confidence went 0.51 → 0.75. `hair_top_y` itself stays an image row, because
that is what cropping uses. Note for tuning: real hair heights of 1.04–1.14 d suggest
`CROWN_K` slightly above 1.0; to be set on the eval set, not guessed.

## 2026-12-03 — MediaPipe start-up notices hidden
**What:** The landmarker is created with the process's stderr (fd 2) sent to the null
device. `config.SILENCE_MEDIAPIPE_STARTUP_LOG` turns this off.
**Why:** MediaPipe's C++ code prints harmless notices ("Feedback manager requires a model
with a single signature inference…") straight to fd 2, and ignores `GLOG_minloglevel`
(tested). All of them appear during creation and none per photo, so only creation is
wrapped. A real failure still raises a normal Python exception, which is shown (tested with
a corrupt model file).

## 2026-12-03 — No padding when edits are not allowed: refuse with a "move back" message
**What:** When the crop for a document with `edits_allowed: false` reaches outside the photo
(by more than `CROP_EDGE_TOLERANCE_PX` = 1 px of rounding), `compute_crop` returns a
`CropFailure`. It holds one failed check per short side, e.g. `crop_space_top`, value = px
missing, and "Move back so there is space above your head." With edits allowed, the
missing area is filled with `background.target`. Straightening (rotating by the eye-line
roll) is also only done with edits allowed.
**Why:** For these documents (UK, Canada, US) the photo must be what the camera took: only
cropping and resizing. Padding adds pixels that were never photographed. On a non-uniform
wall that shows as a visible band, and it is an edit either way. A refusal with a concrete
instruction gets a usable retake, while a padded photo could be rejected after the customer
has paid. On the test photo this refuses `ca-passport` (37 px short at the top). The crop
could fit by moving down 37 px, putting the head top at ~0.35 of the leftover space instead
of 0.42. That would be a rule change (`HEAD_TOP_MARGIN_SHARE` as a range, not a point),
so it is not done silently.

## 2026-12-03 — JPEG size: binary search on quality; strict reading of "KB"
**What:** `encode_jpeg_to_size` finds the HIGHEST quality in 40–95 whose file is <= max_kb
(about 6 encodes), then checks min_kb. `max_kb` is read as x1000 bytes and `min_kb` as x1024,
the stricter meaning of each. crop: false outputs (UK digital) that cannot meet max_kb are
shrunk in 10 % steps, never below the minimum size. All files carry an sRGB ICC profile.
Input photos with another profile (e.g. Display P3) are converted to sRGB on load.
**Why:** File size grows with quality, so binary search gives the best-looking file that
passes. A fixed quality would be too big for some photos (US digital: 240 KB at 1200 px
needed quality 93 on the test photo) and needlessly low for others. Offices do not say whether 1 KB is 1000
or 1024 bytes, and a file that passes under both readings passes either upload form. Some
offices ask for sRGB (US: "sRGB 24-bit"). The tag must match the pixels, hence the
conversion on load.

## 2026-12-03 — Verify every output from its own file
**What:** After export, each output's first file (the JPEG) is decoded and measured again:
`measure_face` on the result, head % (hair top: the person mask put through the same crop
and resize, searched with the NEW landmarks; crown: from the new landmarks), eye midpoint
within 3 % of the centre (`VERIFY_CENTRE_TOL`), exactly one face, and the pixel size, DPI
tag and byte size read back from the file. Each is a structured check in the report. A
document is all or nothing: if any output cannot be made, no files are returned.
**Why:** The crop is computed from the source photo's numbers; the customer receives the
file. Measuring the file catches errors in the crop maths, the rotation, the resize or the
encoder that a check on our own intermediate numbers would repeat rather than catch. It
costs ~20 ms per output (one landmark pass). It already found a real problem (next entry).

## 2026-12-03 — Second landmark pass on a portrait crop (face.refine_face)
**What:** `analyse` measures the face on the full photo, then again on a crop around it
(eye midpoint ± 2.2 eye-to-chin distances high, width 0.78 × height, clamped to the
photo), and uses the second result shifted back to photo coordinates. face_count stays from
the full photo. `config.FACE_REFINE` turns it off.
**Why:** The verify step found every output's head 1.3–3.3 points larger than the crop
aimed for. On the 16:9 fixture, eye-to-chin measured on the full frame was 4–5 % shorter
than on ANY portrait crop of the same face (15 crops: 5 framings x 3 sizes;
+3.5 % to +5.7 %). Rescaling the whole photo changed it by only ±1 %. A zoomed overlay showed the crop's chin point on
the chin edge and the full-frame one ~11 px (of ~250) too high. Crown-based documents
double the error (head = 2 × eye-to-chin with `CROWN_K` = 1). With the second pass,
verified head % is within 0.5 points of the target for all 8 documents that fit. Cost:
one extra landmark run (~20 ms). Head-top confidence on the fixture went 0.93 → 0.97.

## 2026-12-03 — Analyse once per photo; the mask is computed even when edits are not allowed
**What:** `pipeline.analyse` (face, background mask, foreground colours, head top) does not
depend on the document. `process_document` then crops, exports and verifies per document
(~0.5 s). The background model runs for `edits_allowed: false` documents too, but its
result only measures the hair top; the output keeps the original pixels (tested
bit-for-bit).
**Why:** A customer may order several documents from one photo, and `process_all_docs` and
the tests run all 9: the ~3 s model step runs once instead of 9 times. The US rules measure
the head to the top of the hair, which needs the person mask even though the background
must not be changed.

## 2026-12-03 — eyes_open combines three signals (EAR, eyeBlink, eyeLookDown)
**What:** `check_eyes_open` uses (1) the eye-aspect ratio from six lid/corner landmarks per
eye, (2) MediaPipe's `eyeBlink` blendshape, (3) its `eyeLookDown` blendshape; the more-closed
eye counts. Fail if EAR < 0.12 or blink >= 0.60 alone; also fail if EAR < 0.18 (narrowed)
AND (blink >= 0.40 OR look-down >= 0.45); one weak signal alone only warns.
**Why:** No single signal separates the photos. On `eyes_half` (eyes visibly half closed)
blink was only 0.23/0.37 in part 3 (0.44 after the refined landmark pass), below any blink
threshold that a normal photo would not also trip; the fixture (eyes open but narrowed by a
slight smile) has blink 0.31, look-down 0.43, EAR 0.20, while eyes_half has EAR 0.14, blink
0.44, look-down 0.48. Lid geometry alone confuses narrowed-but-open eyes with half-closed
ones; blendshapes alone miss half-closed ones. Requiring two signals to agree for the
"half-closed" fail keeps the fixture passing and fails eyes_half. Margins are small
(provisional, 5 photos): re-tune on the eval set.

## 2026-12-03 — Roll fails only for documents without edits
**What:** `check_pose`: yaw > 8° or pitch > 10° always fail. Roll (head tilt): for
`edits_allowed: false` it fails above 4°; for `edits_allowed: true` it never fails and only
warns above 15°.
**Why:** Yaw and pitch cannot be fixed afterwards (the face is turned in 3-D). Roll can: the
crop already straightens the photo about the eye midpoint when edits are allowed (part 4),
so a tilted head gives a correct output. Rotating is an edit, so for no-edit documents
(US, UK, Canada) the tilt stays in the photo and must fail. Above 15° the rotation is large
(more resampling, more padded corners), so the customer is warned.

## 2026-12-03 — A failed photo's files are still made, marked "preview"
**What:** The verdict is the worst level over the quality checks, crop refusals and verify
checks. If it is fail, the files and sheet are still produced, but the report says
`status: "preview"` (`ok: false`); `"final"` only for pass/warn; `"none"` when no files
could be made (no face, crop refused, size impossible). `verified` keeps part 4's meaning
(the files themselves are right).
**Why:** The customer should see what went wrong on their own photo (a watermarked preview
next to "keep both eyes open" is clearer than a bare refusal), and staff can review a
borderline fail. Keeping the status in the report — not deleting files — means later
parts decide from one field: only `final` may be paid for and downloaded unwatermarked.
Crop refusals still make nothing: for no-edit documents there are no pixels to make the
missing part from.

## 2026-12-03 — Graded Check (pass / warn / fail)
**What:** `Check` now has `level` and `message` (was `passed`, `message_for_user`);
`passed` is a property (`level != "fail"`), and `to_dict` still includes it.
**Why:** Many problems are worth telling the customer about without rejecting the photo
(slight smile, white top on a white background, a tilt we can straighten). One type for
crop, verify and quality keeps the report uniform (CLAUDE.md rule 5).

## 2026-12-03 — Quality thresholds: one dict in config, overridable per document
**What:** All limits in `config.QUALITY` (provisional values, tuned on eval/photos and the
fixture); a document may override keys with `"quality_overrides"` in its rule JSON;
unknown keys stop start-up. Fixed measuring settings (blur sizes, colour families) are
plain config constants, not overridable.
**Why:** CLAUDE.md rule 7 (one place to tune against the eval set), while a country with
a stricter rule (e.g. smaller tilt) can tighten it as data (rule 1), not code.

## 2026-12-03 — Child relaxations via an age_group argument
**What:** `process_document(..., age_group=None | "under_10" | "under_6" | "under_1")`; a
younger group also gets the older groups' relaxations. A relaxed check never fails (fail →
warn): eyes_open, gaze, expression, pose, head size, eye line. CLI `--age`.
**Why:** The rules say what is relaxed but the engine cannot tell a child's age from the
photo reliably; the customer states it when ordering. Downgrading to warn (not skipping)
keeps the measurement visible in the report.

## 2026-12-03 — Background and contrast measures
**What:** Background (no-edit documents): background pixels inside the output's crop box,
analysed at 480 px: texture (mean |luma − local average|), evenness (p95 − p5 of smoothed
luma) and the median CIELAB colour against families in `config.BG_COLOUR_FAMILIES`.
Contrast (replaced background): share of the person's edge ring (hair above the eyes,
clothes below the chin, face excluded) within ΔE 24 of the new colour; warn at 40 %.
**Why:** Every eval photo with a sofa or classroom behind the person had an evenness range
of 70–180 vs ~0 for a plain wall, so the range does most of the work; texture catches
patterns. For contrast, the white top on white measured 68 % vs 4 % for the fixture's
patterned top. Contrast only warns, so a white hijab can never fail a photo (rule 6).
## 2026-12-03 — head_touches_side measured on the output's mask, upper head only
**What:** The verify step measures, on each cropped output's own person mask, the share of
rows from the head top down to halfway between eyes and chin in which the mask reaches the
left/right edge (strip = 0.5 % of the width). Worst over the outputs; fail above 3 %
(`head_side_touch_max`). `framing_side` (face landmarks vs the SOURCE photo's sides) stays,
for a cheek cut off by the camera frame.
**Why:** The first part-5 version only had `framing_side`, which never looks at the output
frame and ignores hair and ears (landmarks), so tilted_smile on the EU visa passed with its
ear and hair on the right edge (64 % of upper-head rows). The crop sizes the head by its
height, not its width, so only the output can show this. Rows from the head top to the
chin were tried first: then long hair hanging beside the neck failed almost every photo at
75 % head sizes, including the fixture (6–10 %). Ending at the nose level keeps skull,
temples and ears. On eval: fixture passes for all 9 documents; classroom fails at
tight head sizes (her hair really is wider than the frame); eyes_closed/eyes_half fail
because the background model kept part of the sofa attached to the hair (a real cut-out
problem, though the message names hair).
## 2026-12-03 — head_touches_side revised: head top to chin, fail above 50 % of rows
**What:** Rows from the head top to the chin (`HEAD_SIDE_ROWS_BELOW_EYES = 1.0`), mask
alpha > 0.5, fail only when contact covers more than `head_side_touch_max` = 0.50 of
those rows. Replaces the nose-level / 3 % version above.
**Why:** At 3 % almost every long-haired photo failed at the tight head sizes. On
eu-schengen-visa: eyes_half 0.20, eyes_closed 0.34, classroom 0.40, perfect 0 pass;
tilted_smile 0.68 fails. Margin is modest (classroom on in-passport 0.44; dark_blue's
large hair 0.57 fails). The nose-level row range separated slightly better (0.26 vs 0.64)
and stays available via the config constant.

## 2026-12-03 — Background checked only above the chin
**What:** `check_background` measures background pixels in the output's crop box (or, when
the crop is refused, the head-and-shoulders area around the person) and only above the chin.
**Why:** perfect.jpg (pure 255 white) failed US/Canada with evenness range 62 (limit 40):
the background model gave alpha 0 to her right shoulder (light lacy shirt on white), so the
shirt counted as dark "background". The region itself was correct (whole photo, crop
refused). Beside and above the head is the background an office judges; below the chin it
is mostly shoulders. After the fix: range 1.1, pass. The missed shoulder is a separate
background-removal issue (for edit documents it would whiten that shoulder).
## 2026-12-03 — head_touches_side: face at the side fails, hair only warns
**What:** The check now also gets `face_side_gap`: the gap between the face landmarks
(forehead, cheeks, chin; no hair, no ears) and the nearest side of each output, in face
widths, measured on the output's own landmarks in verify. Below
`head_side_face_margin_min` (0.02) it fails. Hair over `head_side_touch_max` with the face
clear is a **warn**: "Some of your hair is cut off at the side — tie it back for a cleaner
photo."
**Why:** A cut-off face is not acceptable to an office; hair past the edge is a cosmetic
problem the customer may choose to accept. On eu-schengen-visa dark_blue (hair 0.57, face
gap 0.30) and tilted_smile (0.68, gap 0.16) now warn; tilted_smile still fails on pose.
All 6 eval photos have face gaps of 0.16–0.31, so 0.02 is far from deciding any of them.

## 2026-12-03 — Accuracy report (part 6)
**What:** `scripts/accuracy_report.py` runs every labelled photo against one document per
group (edits: eu-schengen-visa, no edits: us-passport) and writes `eval/report.html`.
- Labels: `eval/labels.csv` (real photos, committed: names only) and
  `eval/variants/labels.csv` (synthetic, from `scripts/make_variants.py`, gitignored with
  the variants because they are real faces). Each row gives the expected verdict and the
  full set of check ids expected to FAIL, per group.
- Variant labels come from what was done to the photo (darkened → exposure, etc.) plus the
  base photo's own label, never from running the checks; otherwise the report could not
  catch a check being wrong. The engine is used only for geometry (face box, person mask).
- Matching: an actual **warn counts as pass** (usable photo). Ids are normalised
  (crop_space_top/left/right → crop_space; verify ids lose their file/output prefix). Per
  check id: true pass, true fail, false fail, missed fail. A check expected to fail that
  never ran is a missed fail ("not run").
- Every mismatch is listed with the measured value next to its threshold.
- The report never changes a threshold: tuning is a human decision, made from the report.

**Why false fails count more than missed fails:** a false fail tells a customer whose photo
is fine to retake it. They are paying for convenience, so being rejected for no reason
breaks trust, and they may leave and not come back. A missed fail (a defect we let
through) is still bad, but there are further chances to catch it: the customer sees the
preview, and the office checks the photo. So the report shows "good photos rejected" first,
in the biggest red tile, gives false fails their own red column, and sorts checks by false
fails first. Its single "customer cost" number weights them 3 : 1 (`FALSE_FAIL_WEIGHT` in
the script, not engine config: it scores the engine, it is not a threshold). This does not
mean missed fails are ignored: a missed fail on a document rule can still mean a rejected
application.

## 2026-12-04 — Sharpness measured on a contrast-normalised face (part 6b)
**What:** `sharpness_value` scales the face crop's luma to a fixed standard deviation
(`SHARPNESS_NORM_STD` = 50, floor `SHARPNESS_MIN_STD` = 5) before the Laplacian.
Thresholds moved to fail 15, warn 25 (were 10 / 20).
**Why:** Laplacian variance grows with the square of the contrast, so a darker or flatter
photo looked "blurry" without being blurred: the accuracy report's classroom__dark scored
9 (fail) and was told to hold the camera steady. Normalised, it scores 63. The mean does
not matter (the Laplacian of a constant is 0), so only the spread is normalised. The floor
stops a nearly uniform crop's noise being blown up into fake detail. On the labelled set the
blurred variants score 4.8 and 7.0, and every photo that is not blurred scores 39–246
(lowest: classroom rotated 8°). So fail 15 is 2× above the blurred photos, and warn 25 is
1.5× below the softest good one. The set has only heavy blur: mild blur is not yet tested.

## 2026-12-04 — Lighting stays a warning; side-lit variants expect a WARN (part 6b)
**What:** `light_ratio_fail` stays 0.45 and `light_ratio_warn` 0.60. The side-lit variants'
labels now expect lighting to **warn** (new optional `edits_warned` / `no_edits_warned`
label columns; the report scores true warn / missed warn).
**Why:** Rule used: raise the fail threshold only if every good photo stays ≥ 0.1 above it
AND both side-lit variants then fail. Lighting ratios: photos labelled pass 0.842–0.879;
side-lit variants 0.557 / 0.562; eyes_closed 0.667 and eyes_half 0.679. Those two are
real photos in ordinary room light, labelled fail only for their eyes. Counting them as
good lighting, no threshold works: to fail both side-lit variants it must be above 0.562,
but to keep 0.1 below 0.667 it must be at most 0.567. Rejecting a good photo is worse than
letting uneven light through with a warning (see the accuracy-report entry), so lighting
stays a warning until the eval set has more real side-lit photos to tune on.

## 2026-12-04 — Resolution checked even when the crop is refused (part 6b)
**What:** `CropFailure` carries the scale the crop would have used. The pipeline gives
`run_checks` the largest scale over the made AND the refused crops.
**Why:** The other source-level checks (sharpness, exposure, lighting, eyes, pose,
expression) already ran on a refused crop; only resolution was missing, because the
enlargement factor came from the crop plan. A customer whose photo is both too tight and
too small should hear both reasons at once, not retake, then be told the second one
(perfect__lowres on us-passport now reports crop_space and resolution). Checks that
measure the finished photo (head size, eye line, head touching the side) still cannot
run without a crop.

## 2026-12-04 — Job queue in Postgres, worked by a child process (part 7)
**What:** Confirms the earlier "No Redis" choice, now built: jobs are rows in `jobs`, claimed
with one `UPDATE … WHERE id = (SELECT … FOR UPDATE SKIP LOCKED LIMIT 1)` that commits at
once; the engine then runs with no transaction open. Failed attempts go back to `queued`
with `run_after` = now + backoff until `job_max_attempts`, then `failed` (order back to
`draft` so the customer can upload again). `locked_until` lets a job whose worker died be
claimed again; a worker that lost its claim cannot overwrite the newer attempt's result.
`python -m app.worker` runs the engine in ONE long-lived child process (`multiprocessing`
pool of 1) that loads the models once; on timeout the child is killed and replaced.
**Why:** No extra service to run, and a job is created in the same transaction as its photo,
so neither can exist without the other. SKIP LOCKED lets any number of workers share the
queue without taking the same job (tested with 8 threads). The child process is the only
way to really stop a stuck job: Python threads cannot be killed. Only the parent writes to
the database and storage, so a killed job leaves no half-written rows.
Rate limits are also in-process (no Redis): they count per API process.

## 2026-12-04 — Guests order with only an email; accounts for history and points (part 8)
**What:** `POST /api/orders` without a session takes an `email`, creates a guest user row
(`is_guest`, no password/name/mobile) and sets a guest session cookie, which is enough to
upload, see previews and (part 10) pay for that order. Order history and reward points need
a registered account. Email is unique only among registered accounts (partial unique index),
so a guest can order twice. Registering with an email that has guest orders does NOT attach
them. Other users' orders return 404, not 403.
**Why:** Most customers want one photo and should not be forced to make an account before
paying. Attaching guest orders on registration would let anyone read another person's photos
by typing their email; linking needs proof of ownership (a verification email, with Brevo
later). 404 stops order ids from being probed.
Session: argon2id password hashes; a JWT (HS256, 7 days) in an httpOnly, Secure,
SameSite=Lax cookie. Stateless, so logout deletes the cookie but a copied token stays valid
until it expires; a token version column can revoke tokens if needed.

## 2026-12-04 — Files only through signed URLs; final files only when paid (part 9)
**What:** Nothing in storage is public. `GET /api/orders/{id}/files` (owner or admin) returns
URLs `/api/files/{id}?exp=…&sig=…`, where sig = HMAC-SHA256(SIGNING_SECRET, "id.exp") and
exp is 5 minutes ahead. Previews are always listed; final files only when the order is
`paid`, and the download route checks payment again. Originals and masks are never served.
Final files are only stored at all when the engine verdict allows delivery; a failing photo
gets previews only. Previews are made in the worker: max 600 px, JPEG q70, "PREVIEW · Photo
One" repeated diagonally over the whole image.
**Why:** CLAUDE.md rules 2 and 4. The signature binds the URL to one file and one expiry, so
it cannot be reused for another file or extended. A separate key from the JWT secret limits
the damage of a leak. The signed URL is the permission (works without the cookie, e.g. in
`<img>`), which is why it expires quickly. The `Storage` interface keeps this working with
R2 later: R2 presigned URLs replace ours, and the paid check at issue time already exists.

## 2026-12-04 — Upload: type from the bytes; originals re-encoded without metadata (part 7)
**What:** The type comes from magic bytes (JPEG, PNG, HEIF `ftyp` brands) and must agree with
Pillow's own detection; extension and Content-Type are ignored. Width x height is read from
the header and refused above `upload_max_pixels` before any decoding. The EXIF orientation
is applied, colours are converted to sRGB, and a new JPEG (q95, no chroma subsampling) is
written from the pixels alone. HEIC via pillow-heif.
**Why:** The file name and Content-Type are chosen by the uploader. A small file can declare
an enormous image (decompression bomb). Writing a fresh file is the simplest way to be sure
no metadata (GPS, serial numbers, XMP) survives; q95 4:4:4 loses very little before the
engine runs. Pillow's global pixel limit is left alone, because the engine shares it.

## 2026-12-04 — Schema changes for parts 7–9
**What:** `users`: `is_guest`, nullable `name`/`mobile`/`password_hash`, partial unique
index on `lower(email)`. `subject_type`: `adult | child | infant` (child = under 10,
infant = under 1 relaxations). `jobs`: `photo_id`, `run_after`, `locked_until`, `result`
(the customer report). `validation_results.value/threshold`: JSONB. Orders record
`rule_version`; the rule files are synced into `document_rules` (+ versions) at start-up and
the worker processes a photo with the order's version.
**Why:** Needed by the guest flow, the queue and the structured report (check values are
often lists like `[lo, hi]`, which NUMERIC cannot hold). A test checks that `schema.sql`,
the Alembic migration and the models describe the same schema.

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
checkout cancels the order's earlier pending payment. (Changed the next day: a late success for
an older session is no longer ignored, see "Any session of an unpaid order can pay it".)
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

## 2026-12-05 — Any session of an unpaid order can pay it; extra payments are flagged for refund (part 10)
**What:** A successful webhook for ANY checkout session of an order (the newest or an older
one the customer still had open), with exactly that session's amount and currency, pays the
order if it is unpaid, in a checkout status (`ready_for_payment`, `payment_failed`,
`pending_payment`) and still passes the photo gate. The order takes that session's terms
(`amount_due_aed`, `points_redeemed`, now stored per payment), and every other open session
is cancelled. If the order is already paid, or cannot be paid now (e.g. a new photo failed
the checks), the payment is recorded as completed with `needs_refund = true`. The order then
shows in the admin queue (`GET /api/admin/review-queue`, field `needs_refund`) until an
admin refunds that payment (`POST /api/admin/payments/{id}/refund`, audited), which leaves
the order, its files and its points alone. A failure of a replaced session changes nothing.
Extra payments never earn points.
**Why:** Ignoring a successful payment because a newer page was opened means the customer
paid and got nothing. Taking the money twice silently is worse. Applying the first success
and flagging any further one keeps both visible: the customer gets the photo, and a person
returns the duplicate. Old-session terms may use points the customer has spent since; the
balance can then go negative, as after a refund.

## 2026-12-05 — Schema changes for parts 10–12
**What:** Migration `0002`: `users.email_verified_at`; `orders.verdict`, `orders.released_at`;
`photos.approved_by/approved_at`; enum values `order_status.refunded`, `photo_kind.debug` (the
check overlay the worker now saves for admins); `jobs.order_id` nullable + `jobs.payload`;
`email_log.user_id/subject/error/sent_at`; new `audit_log` (admin, action, target, before,
after, note); `document_rules.price_aed` dropped (all values were 0). Migration `0003`:
`payments.points_redeemed` and `payments.needs_refund` (+ a partial index on the flagged ones).
**Why:** The checkout gate and the admin list need the verdict on the order; release is a
separate fact from payment; emails like verification belong to no order; every admin action
must be traceable.


## 2026-12-05 — One origin for the website and the API (part 14)
**What:** The browser only ever calls `/api/...` and `/mock-pay/...` on the website's own address.
In development the Vite server proxies both to FastAPI (`server.proxy`, and `preview.proxy` for
`vite preview` of the built site), adding `X-Forwarded-For`. In production the same: one domain,
the web server sends `/api` and `/mock-pay` to FastAPI and serves `dist/` for the rest:

```nginx
location /api/      { proxy_pass http://127.0.0.1:8000; proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for; client_max_body_size 16m; }
location /mock-pay/ { proxy_pass http://127.0.0.1:8000; }   # test mode only
location ~ ^/orders/[^/]+/?$ { try_files /orders.html =404; }
location = /verify-email     { try_files /verify-email.html =404; }
location ~ ^/(login|register|account|start|camera|check|pay|admin)/?$ { try_files /$1.html =404; }
```
(uvicorn must then run with `--proxy-headers --forwarded-allow-ips=<proxy ip>` so rate limits
see the customer's address.)
**Why:** The session cookie is httpOnly and same-origin, so no CORS-with-credentials, no
third-party-cookie blocking (Safari), no mixed content (https page → http API), and it works
unchanged from a phone on the Wi-Fi, where "localhost" would be the phone itself.

## 2026-12-05 — Mock checkout links are relative
**What:** The mock provider returns `redirect_url = /mock-pay/{session}` and its "Back to your
order" link is `/orders/{id}`, both relative (not built from `PUBLIC_API_URL`/`FRONTEND_ORIGIN`).
**Why:** The mock page is reached through the website's own origin, so relative links work from
the laptop (`http://localhost:5173`) and the phone (`https://192.168.x.x:5173`) without changing
`.env`. Ziina returns its own absolute hosted-checkout URL, so nothing changes for it.

## 2026-12-05 — Pages, pretty URLs and the order id between pages
**What:** Each step is its own HTML page with its own React root (as before): `start`, `camera`,
`check`, `pay`, `orders`, `verify-email`, `login`, `register`, `account`. A tiny Vite plugin
rewrites `/orders/{id}` → `orders.html` and `/verify-email`, `/login`, `/register`, `/account`
→ their files, in `vite` and `vite preview`; production uses the nginx rules above. `base` is
now `/` (absolute asset URLs) so a page at `/orders/abc` finds `/assets/...`. The order id
travels like the selection: `?order=` in the URL first, `sessionStorage` second.
**Why:** The emails link to `/orders/{id}` and `/verify-email?token=` exactly; a router library
would be a new dependency for nine pages that do not share state. URL-first keeps reloads and
shared links working.

## 2026-12-05 — Upload with XMLHttpRequest, checks before sending, polling that survives drops
**What:** `uploadPhoto` uses XHR (`upload.onprogress` drives the progress bar). Before sending, the
browser checks size (15 MB, same as the API), emptiness and the first bytes (JPEG / PNG / HEIC).
Polling `GET /api/photos/{id}` backs off from 0.8 s to 3 s, keeps going when the network drops
("Connection lost — still trying…"), and gives up after 4 minutes. Every error the customer
can see is in `src/api/messages.ts`; the API's own messages are shown as they are.
**Why:** fetch has no upload progress. A 10 MB HEIC on mobile data takes long enough that a
silent spinner looks broken. Pre-checks give the answer immediately instead of after a long
upload. Phones lose the connection for a few seconds all the time; that must not end the wait.

## 2026-12-05 — End-to-end tests with Playwright and a fake camera
**What:** `@playwright/test` (dev dependency, Chromium only). `e2e/make_fixtures.py` turns the test
photo into a Y4M video that Chromium plays as the webcam
(`--use-file-for-fake-video-capture`). Two tests: happy path (camera → check → mock pay →
download; the WARN photo is approved through the admin API by a test admin that
`e2e/ensure_admin.py` creates with a random password per run) and a failing photo (US passport:
cream wall) that ends on the retake screen with the reasons shown. They run against the real
API and worker.
**Why:** The brief asks for real-browser tests of the whole flow; only Chromium can fake a
webcam from a file. Approving through the API keeps the test honest (the release rule is not
switched off for tests). The face photo stays out of git, like the other fixtures.

## 2026-12-05 — Admin panel: one page, sections from the URL hash
**What:** `/admin` is one HTML page (`admin.html`, `src/admin/`). The part after `#` picks the
section: `#/review`, `#/orders?status=paid`, `#/orders/<id>`, `#/rules/<slug>`, `#/settings`,
`#/audit`, with a ~20-line hook over `hashchange` (`src/admin/hash.ts`). Admins only: anyone else
(no session, a guest, a customer), and any 401/403 from the admin API, goes to
`/login?next=/admin#<section>`. The API checks the role on every call anyway; the page check
is only so nobody sees an empty admin screen.
**Why:** It is one tool for staff, not customer steps, and its sections share the session and
the layout. The hash gives deep links (the dashboard links to filtered lists) and a working
back button without a router library or more nginx rewrites (one `/admin` rule).

## 2026-12-05 — Admin "today" is the admin's local day; search; rule restore
**What:** `GET /api/admin/stats` and the orders list take `tz_offset_min` (the browser's offset
from UTC), so "orders today" and date filters use the admin's calendar day (Dubai midnight, not
UTC midnight). The orders list takes `q`: part of the email, or the start of the order id (the
admin pages show the first 8 characters). `POST /api/admin/documents/{slug}/restore` saves an old
version's rule as a NEW version, after validating it against today's schema; history is never
rewritten, and the audit log records `document.restore`.
**Why:** A Dubai admin at 02:00 would otherwise see yesterday's UTC numbers. An offset instead of
a zone name, because `zoneinfo` needs the extra `tzdata` package on Windows. Restore-as-new-version
keeps every order's `rule_version` pointing at the rule it was really processed with.

## 2026-12-05 — Review queue keyboard and decisions
**What:** One card per order (unwatermarked outputs and the debug image through
`/api/admin/files`, the checks with value vs threshold, problems first and passed checks folded).
J/K move between cards, A approves, R starts a rejection (the note is required; Ctrl+Enter
sends). Keys are ignored while typing. A FAIL can be overridden only on the order page, only when
the API says `can_override_fail`, and only with a note; it overrides the whole verdict (no
per-check overrides). Refunds always go through a confirm dialog.
**Why:** Reviewing is repetitive; the keyboard keeps it fast, and the note rules match the API's
(a rejection note goes into the customer's retake email; an override must say why).

## 2026-12-05 — Larger, lighter preview; head-size guides
**What:** Watermarked previews are 1000 px on the long side (was 600), JPEG q75 (was 70). The
watermark is lighter: smaller text (shorter side / 18), about a third of the repeats, opacity
0.45 / edge 0.4. The grid is anchored on the face: one copy of the text is centred on the eyes,
so the rows above and below cross the forehead and the mouth/chin (tested: no horizontal band of
the face area is free of text). The engine report gets `guides` per output (allowed head-top
band, measured head top, chin), as fractions of the output height, served with `/files`; the
customer can overlay them on the preview and in a zoomable lightbox.
**Why:** At 600 px with a dense mark customers could not judge their photo. Size alone is not
what protects the preview (a 1000 px crop is close to a real digital photo): text across the
eyes, nose and mouth is, which is why the grid is anchored on the face rather than just spread
thin. The band comes from each output's own head_height_pct check (exactly what was tested);
fractions keep the overlay right at any display size. Previews made before this keep the old
look; old orders have no guides and the toggle is hidden.

## 2026-12-06 — Edges without halo; edge quality as a metric
**What:** Background edges: the halo rule also acts on mid-grey walls (contrast gate); the model's
alpha ramp is sharpened where the photo is flat; see-through pockets in the hair zone are closed;
the shoulders get a closed, smoothed outline with a narrow soft edge (no hair refinement there);
old-wall pixels in the hair are recoloured and edge brightness is capped at the brightest nearby
person pixel. `engine/edge_quality.py` counts halo pixels (on the target colour and on a dark
probe colour), hole pixels at the hair top and old-wall pixels. The accuracy report shows these
per photo and in total; `scripts/quality_gallery.py` builds `eval/quality.html` (before / isnet /
8-bit BiRefNet side by side, same zoom boxes).
**Why:** "Grey patches" and a light rim at the hair top were the main visible flaws. A light glow
cannot be seen on white, hence the dark probe. The score is a **metric, not a check**: it must
never fail a customer's photo, only compare engine versions. It imports only helpers that also
existed before the fixes, so it can score the old engine (a git worktree) the same way.

## 2026-12-06 — Final files re-made with 8-bit BiRefNet after payment
**What:** Checks and watermarked previews keep the fast model (isnet, ~2 s). After payment (or an
admin approval) a `render_final` job re-makes the final files with `FINAL_BG_MODEL` (default
`birefnet-portrait-int8`: BiRefNet with MatMul weights quantised to int8 by
`scripts/quantize_model.py`, run with ONNX Runtime's memory arena off). Its own timeout (600 s)
and queue lock. Any model failure (error, out of memory, timeout, result not deliverable) or the
job running out of attempts releases the preview-model files; the reason goes in `jobs.result`.
Meanwhile the order page says "Preparing your final photo".
**Why:** BiRefNet's hair edges are clearly better but take minutes on a CPU: too slow while the
customer waits for the check, acceptable once they have paid. BiRefNet's peak memory is several
GB, so on an 8 GB laptop it runs with the arena off (each buffer freed after its layer) and with
int8 weights. A paid customer must always get files, so the fallback is the files they already
saw in the preview.

## 2026-12-07 — Worker start-up recovery for stuck paid orders
**What:** When the worker starts, `recover_stuck_finals()` finds orders that are paid, not
released, and have no `render_final` job queued or processing for their latest upload. If none
failed (and a final model is set) it queues a fresh one; otherwise it releases the preview-model
files. Each order row is locked (`FOR UPDATE`) while deciding.
**Why:** The disk filled up during the quality round: a job can be marked failed and then the
release that should follow (`_on_final_failed`) fail too, leaving the customer on "Preparing"
forever with nothing in the queue. A processing job whose worker died is NOT touched: the queue
already retakes it when its lock expires. Only one fresh try, because a model that failed every
attempt will not do better now; the customer gets the files they saw in the preview.
The row lock makes two workers starting together handle each order once.

## 2026-12-07 — e2e runs use the fast final model
**What:** `backend/scripts/e2e_stack.ps1` starts the API and the worker with
`FINAL_BG_MODEL=isnet-general-use`; the happy and admin specs wait for "Ready to download" with
`waitForReady` (up to 4 min), and the per-test timeout is 7 min.
**Why:** The specs test the flow, not the model. With the 8-bit BiRefNet final the order spends
2-3 min on "Preparing your final photo" and the old 15 s expectation timed out. Both processes
need the setting: the API decides at payment whether to queue `render_final`, the worker picks
its model. The longer wait keeps the specs passing (slowly) against a normally started stack.

## 2026-12-07 — Models stay inside the project; no user-folder caches
**What:** The ONNX and MediaPipe models live in `backend/engine/models/` (gitignored, downloaded by
`scripts/download_models.py`) and are loaded by path from `engine/config.py`; `U2NET_HOME` and
rembg's `~/.u2net` cache are not used. Playwright's browsers live in
`F:\photo-one-models\ms-playwright` (`PLAYWRIGHT_BROWSERS_PATH`).
**Why:** After the move from C: to F: (C: full), none of the project's ~2.2 GB of models was in
the user folder: we never installed the rembg package (it clashes with opencv-contrib, see
above), so nothing was ever cached there. Keeping the models in the project means they move with it.

## 2026-12-09 — 8-bit BiRefNet vs isnet on the edge examples
**What:** `edge_debug.py --models birefnet-portrait-int8` on the five examples (8.7 min in all,
60-125 s of model time per photo). Both models: 0 halo pixels on white and on the dark probe.
BiRefNet keeps the whole person on every photo; isnet drops both arms (tilted_smile), the left
arm (the real upload), cuts a notch into a shoulder (perfect) and keeps a flap of wall beside
the hair (the real upload). BiRefNet's hair outline follows the real hair; isnet's is a smooth
dome or a ragged fringe. (Which model makes the final files: see "Final model per machine" below.)
**Why it matters for the metric:** the edge score did not see any of the big differences (it
looks at the edge band only), and counted see-through between real hair strands at BiRefNet's
rim as "holes" (classroom 221 vs isnet 77). The gallery now says so; judge it by the pictures.

## 2026-12-09 — Studio finish for documents that allow edits
**What:** `engine/finish.py`, only where the rules allow edits and set a background target
(AE, EU, IN; never CA / GB / US). At source resolution on the person's colours: white balance
from the old wall (used only when it is light and nearly grey; half the cast removed, each
channel within ±8 %), an exposure lift from the person's brightest 1 % (never darker, at most
+25 %), a skin-tone guard (the face may change at most 5 L* / 3 a*b*; a larger change scales the
whole tone step down), colour-noise reduction (bilateral blur of Cr/Cb only), grain matched to
the face's measured noise in the edge band, a light wrap of the new background on the outer
edge (not the face), and edge softening to the photo's own sharpness (re-blur gradient ratio)
inside the band where edge colours were estimated. After the resize: an unsharp mask on
brightness, not within 2 px of the outline, then every pixel whose resized mask is < 0.01 is set
to exactly the target colour. All numbers are `FINISH_*` in `engine/config.py`; the engine
report gets a `finish` block with what was measured and done.
**Why:** customers compare with studio photos. Background colours stay rule data (white for
AE / IN, #EBEBEB only for the EU, which accepts light grey); print DPI already comes from each
output's `dpi`. Tone is referenced on the wall and the person's highlights, not on skin, so dark
skin is not "corrected" towards light skin; the guard is a hard limit on top. Sharpening must
come after the resize (the resize would undo it) and must not touch the outline (a rim on
white). Nothing moves pixels geometrically: no reshaping. Quality checks read the original
photo, so the finish cannot change a verdict except through verify (re-measured from the file);
on the five examples, for both models and both documents, every verdict was unchanged. Edge
softening measured 0 on all five: their masks are already as soft as the photos; it acts only
when a mask is crisper than a soft (e.g. webcam) photo. Fixed grain seed: the same photo always
gives the same file.

## 2026-12-09 — Final model per machine: isnet on the laptop, BiRefNet on a server
**What:** `FINAL_BG_MODEL` defaults to empty: the isnet files made at upload are the final
files, released at payment. Setting `FINAL_BG_MODEL=birefnet-portrait-int8` (API and worker)
re-renders after payment with the 8-bit BiRefNet (`render_final` job).
**Why:** BiRefNet looks better (see the entry above) but needs several GB of RAM and 1-2 min per
photo on a CPU; on this 8 GB laptop it competes with everything else. A server with more RAM
turns it on with one setting; the code path is the same and the e2e tests run it with isnet.

## 2026-12-09 — Mask clean-up: border-safe closing, hair colour, unsure flaps, head-top dents
**What** (`engine/background.py`, settings in `engine/config.py`):
- `close_mask`: morphological closing with the image padded by zeros. OpenCV's default border
  counts as "foreground" for a closing, so a strip of wall at the photo's edge next to a
  shoulder was filled in (isnet's blocky shoulder notches on dark_blue).
- Hair colour matting in `refine_edge`: in the hair zone, uncertain edge pixels are re-decided
  by where their colour lies between the nearby wall colour and the nearby hair colour (from a
  ring just inside the hair), only when the two differ enough and the pixel lies near the line
  between them. Brightness alone cannot separate black hair from a navy wall.
- `drop_unsure_far`: in the hair zone, mask pixels the model was unsure of (raw alpha < 0.9)
  and more than 0.05 face widths from anything it was sure of are dropped (isnet kept a flap
  of grey wall beside the hair on the real upload, raw alpha <= 0.89). A first version keyed on
  thin shapes missed it once the flap joined the shoulder; "unsure and far" does not depend on
  shape.
- `fill_hair_holes` / `close_head_top`: inside the hair outline, see-through pixels far from
  the wall's colour are the person; above the eye line, dents up to 0.12 face widths in the
  outline are closed where the colour is not the wall's. BiRefNet cut a notch at the hair
  parting on dark_blue (white on the white background).
**Why:** each fixes a defect seen in the gallery; each is limited to a zone (hair, top of the
head, shoulders) and only ever moves alpha towards what the colours support, so a real gap
showing the wall stays a gap. Halo stays 0 on all five photos for both models.

## 2026-12-09 — Studio finish: grain and edge softening actually applied
**What:** the edge sharpness is now measured on the outline's ridge (where the mask goes from
background to person and the photo has contrast there), the photo's blur and the mask's blur at
the same pixels, and the difference is added as blur in the edge band (capped). Grain is the
face's measured noise (robust: median absolute deviation of a high-pass), slightly correlated
like camera noise, added in the edge band where the colours were re-estimated.
**Why:** both measured 0.0 on every photo: the old measurement averaged over the whole band
(mostly flat), so the photo always looked as sharp as the mask, and the grain was compared
with a band that already had the photo's own grain. `quality.html` shows the values and a
"change x8" crop (where the finish changed pixels) so it can be checked.

## 2026-12-09 — Development upload limit
**What:** with `ENVIRONMENT=development` the upload rate limit is `DEV_UPLOAD_RATE` (200 per
10 min, per IP and per user) instead of 10. Tests run with `ENVIRONMENT=test`.
**Why:** testing the camera and the e2e runs hit 10 uploads in minutes. Production is unchanged.

## 2026-12-09 — Logout revokes the session token
**What:** `users.token_version` (migration 0004); every session JWT carries it as `tv`; a token
whose `tv` differs from the column is refused; logout adds 1 (one SQL UPDATE). Old tokens
without `tv` count as 0.
**Why:** a JWT is valid until it expires, so clearing the cookie did not end a copied or
stolen session. A version per user is one integer column and one check on a row that is read
anyway (the role comes from the DB). It signs the user out on all devices at once; per-device
sessions would need a sessions table, not needed yet.

## 2026-12-09 — Demo through a Cloudflare quick tunnel
**What:** `backend/scripts/demo_up.ps1` builds the site, opens `cloudflared tunnel --url`
(a temporary https://*.trycloudflare.com address, no account) and starts API, worker and
`vite preview` with `FRONTEND_ORIGIN` / `PUBLIC_API_URL` set to that address. Vite allows
`.trycloudflare.com` hosts. `backend/scripts/reset_dev_db.ps1` starts the development database
from empty (refuses unless ENVIRONMENT=development and the database is local).
**Why:** a client can try it on their own phone with no hosting set up; HTTPS lets the phone
camera work. The site is public while it runs (payments are the mock provider), so it is only
started by hand.

## 2026-12-09 — Phone test: tighter India crop relaxed, BiRefNet final again, gentler sharpening, no-edit wall message
**What:**
- `in-passport` head height 80-85% -> **70-80%** (PROVISIONAL, `to_confirm` note). The crop aims
  at the middle (75%).
- `FINAL_BG_MODEL` default back to `birefnet-portrait-int8` (supersedes "Final model per
  machine" above). Previews and checks stay isnet; if the BiRefNet render fails (error, out of
  memory, timeout) the isnet files are released, as before. `FINAL_BG_MODEL=` turns it off.
- Studio-finish sharpening 0.35 / sigma 0.8 px / threshold 2 -> **0.10 / 0.6 px / 4**.
- Documents where edits are not allowed (CA, GB, US): the background check's message says the
  background can't be changed for this document, names what is wrong (too little wall
  visible, objects / pattern, shadow / uneven light, wrong colour) and asks for a plain light
  wall. `GET /api/documents/{slug}` returns `background_notice` with the same point, so the site
  can say it before the photo; `null` where we replace the background.
**Why:** on a real phone photo 80-85% cut the hair at the sides and showed no shoulders;
the consulate's "face covering 80-85% of the frame" probably does not mean head height, and
Photo One has not answered yet. Memory is free after the reboot and BiRefNet is clearly better
on the phone photo (holes 0 vs 259, old-wall pixels 72 vs 265). Phone JPEGs are already
sharpened by the camera, so our sharpening made hair and skin crunchy; now it only restores
what the downscale softened. A customer whose wall is wrong for a no-edit document must know
we cannot fix it afterwards, or they keep retaking with the same wall.

## 2026-12-09 — Demo studio mode (studio framing + retouch), separate from documents
**What:** `engine/studio.py`, on only with `DEMO_STUDIO=true` (API and worker;
`demo_up.ps1 -Studio`). `studio_document(doc)` keeps the document's slug and outputs (same
pixel sizes) but sets studio framing: head aimed at 57.5 % (middle of 55-60 %) of the height,
6 % space above the hair, face centred, white background, edits allowed. If the photo ends
just under the chest the head grows (up to 70 %), checked on the rotated box's bottom corners,
rather than leaving white below. The retouch (in `finish_source`, before compositing): skin
smoothing with a self-guided filter plus part of the pore texture put back, on a skin mask from
the face's own colour (Mahalanobis in Lab) with eyes, brows and lips cut out by landmarks;
face shadows lifted towards the face's 75th-percentile light; under-eye lift towards the
cheek; S-curve contrast and clarity (weaker on skin); eye whites less red / yellow; warmer
skin; vibrance. A skin-tone cap (3 / 5 / 7 L* for light / medium / strong) scales the light
steps down. Crisp edge: alpha contrast x1.3, no light wrap, no edge softening. Three
strengths in `STUDIO_RETOUCH_STRENGTHS`, shown side by side in `quality.html`.
**Why:** a studio look sells the demo, but it breaks the document rules (head size, and
passport offices reject retouched faces), so it can never touch real document files: it is
a separate switch, verified against its own framing numbers, and the report carries a
`studio_notice`. The skin cap exists because brightening the skin itself would lighten the
customer's complexion, which is not "natural" retouching. No new dependency (OpenCV only).


## 2026-12-09 — Studio mode: soft edge + wrap, neat hair silhouette, old wall out, gentle under-eye
**What:** after feedback on the medium look. (1) Under-eye lift cut to about a third
(0.12 / 0.18 / 0.25) and only towards the per-pixel surrounding cheek, `max(surround - L, 0)`,
with a soft band: it can never be brighter than the skin around it. (2) The crisp edge is
gone: the normal photo-matched soft edge plus a light wrap (`STUDIO_WRAP_STRENGTH`), and
`clean_edge_colours` takes the colour of the semi-transparent edge from the solid hair inside,
so no grey or white fringe from the old wall. (3) `neat_hair` (before the retouch), only in the
hair region (dense hair-coloured pixels) and never near the face hull: the outline is opened
(loose frizz off), closed and smoothed; small holes between curls are filled with the local
hair colour. (4) Old wall kept by the mask (glints, the patch below the chin): grey (low
chroma), clearly lighter than the hair, reaching the real background (repeated passes, so wall
behind one strand is found next), bordered by hair, and not bigger than (0.5 x face width)^2,
becomes background. A big removed area stays open (white) rather than painted as a flat blob.
**Why:** the light patches came from lifting towards a cheek level that was brighter than the
skin right next to the band. The wall test uses colour, not closeness to the wall's median,
because wall seen through curls is shaded by them (48-85 L* on the phone photo). The touch,
hair-border and size tests keep white shirts and white patterns on dark clothes (enclosed by
fabric, or bordered by skin) untouched. Not a helmet: inside the hair nothing is repainted,
only outline and holes change. No new dependency.

## 2026-12-09 — Phone test (evening light): studio previews, headroom, studio tone, clean demo restart
**What:** (1) The preview the phone got was not studio: `compute()` already makes previews from
the studio output, but the job ran on a worker started before the latest code and without
`DEMO_STUDIO`. `demo_up.ps1` now first stops every earlier demo window and any API / worker /
site of this project (by its `.venv` python and frontend path, with child processes), waits for
the ports, and after start checks `/health`'s new `demo_studio` against `-Studio`; the worker
logs "demo studio mode: ON / off" at start. (2) Headroom: the normal crop keeps at least
`CROP_MIN_HEADROOM_PCT` = 8 % of the height above the hair (only head targets above ~81 % are
affected); studio top margin 6 → 8 %. (3) Studio tone, after smoothing: no brightening of a face
already bright (`STUDIO_BRIGHT_FACE_L`); a cool cast on the skin is turned back to a warm hue
(b* raised to max(9, 0.85 a*), capped), and the same share of blue is taken out of the hair /
head covering, more in highlights; a black point (darkest 1 % towards L* 10, the face and lips
mostly spared); S-curve contrast pivoting on the face's own median; eye whites' b* pulled to
+1.5, a blue tint fully at every strength. All weights use the smooth (feathered) skin zone.
**Why:** on the evening photo the wall was warm (lamp) and the face cool (window): the wall-based
white balance made the face bluer (skin b* 2, eye whites b* -6) and the darkest person pixels
were L* 29 (flat). Per-pixel skin weights showed as blotches on the chest and lines at the
hairline, hence the feathered zone. The cast fix is on skin only because with mixed light a
whole-person shift turned a grey top beige. Hair blue is judged from the skin's cast, not from
the hair's own colour: under that light even the darkest hair was blue (b* -18), so colour alone
cannot tell blue-lit hair from a blue scarf; taking out only that share keeps a scarf blue. The
contrast pivot moved off mid-grey because it darkened every dark-skinned face. Also found: the
dev database's in-passport rule was admin-edited (5 Dec), so the database owns it and orders
still get 80-85 % heads, not the rule file's 70-80 %. Not changed here (admin edits win by
design). No new dependency.

## 2026-12-11 — Public GitHub repo: history cleaned, README, CI
**What:** Before the first push, the whole history was scanned (paths ever added, every
diff for keys / tokens / passwords / emails / local paths, the images still in history).
No `.env`, secret, customer or eval photo was ever committed; the landing-page images are
generated. `docs/requirements.pdf` (the client's spec) was removed from every commit
(`git filter-branch`, then reflog expiry and gc) and is now gitignored; a private copy lives
outside the repo. All commits now carry the GitHub no-reply address. Frontend package
renamed from the template's "naiade" to "photo-one". CI (`.github/workflows/ci.yml`): the
fast pytest suite against a Postgres 16 service, plus the frontend type-check and build.
**Why:** a client's document is not ours to publish, and once it's pushed, a later delete
leaves it in history. The rewrite was safe because nothing had been pushed yet, and a full
copy of the folder was taken first. CI runs without models or face photos (large / private):
those tests already skip with a reason, so a clean checkout runs 327 tests and skips 124.

## 2026-12-11 — Camera guide for studio framing, live studio preview

Real test: the oval was sized for the strict passport crop (head 70-85 % of the photo), so in
demo studio mode the customer had to come uncomfortably close for a photo the server then
re-framed with a much smaller head anyway.

- **The API says how the photo will be framed.** `GET /api/documents/{slug}` gains `studio`
  (head %, max head %, space above the hair, background) when DEMO_STUDIO is on, read from
  engine/config.py STUDIO_*: one source for the numbers, and the camera page needs no extra
  call (`/health` is not behind the site's `/api` proxy). The no-edit "background notice" is
  dropped in studio mode, which always replaces the background.
- **Guide in studio mode:** head 57.5 % of the frame with 8 % above the hair, like the server's
  crop; the frame fills 80 % of the camera height in selfie mode (head about 46 % of the frame
  height instead of 59 %). Accepted head size 0.7-1.19x (normal: 0.86-1.12x). Too few head
  pixels (laptop webcam) is a hint, "For best quality, move a little closer", not a block. In
  normal mode it still blocks: a document print must be sharp.
- **Frame = the output photo:** exact output aspect, square corners, everything outside it
  darkened (was: only outside the oval), so the framed area reads as the final photo.
- **Live studio preview** (toggle, on by default, remembered per visit): MediaPipe
  ImageSegmenter with the selfie segmenter model (250 KB, fetched by tools/fetch-mediapipe.mjs
  like the face model; no new npm dependency) on a 256 px (phone: 160 px) copy of the video.
  The mask is blended over time, put through a smoothstep and scaled up over the preview, which
  gives the soft edge. Colour: studio white, or the document's background when the server
  replaces it (Schengen light grey); no preview when the real wall stays (edits not allowed).
  Preview only: the photo is still the untouched full-resolution video frame.
- **CPU delegate, time-based cadence.** Measured on the laptop: the GPU delegate took
  0.8-1 s per mask (reading it back from the GPU stalls the pipeline the face tracker shares);
  CPU about 15-35 ms. Masks are made at most every 66 ms, and never use more than 30 % of the
  main thread (a slow phone segments less often; the video is still drawn every frame with the
  latest mask). Warm-up masks are left out of the timing average. `?debug=1` shows the numbers
  for tuning on a real phone.

## 2026-12-11 — Final studio mode: AI-retouched studio portrait (demo only)

Goal: a normal laptop or phone photo taken at a comfortable distance becomes a professional
studio portrait (head and upper chest, bright clean face, soft studio wall). Behind
DEMO_STUDIO only; with it off the passport pipeline is unchanged (process_document branches to
process_studio, engine/portrait.py, and nothing else changes).

- **Framing:** head 40-45 % of the photo height, 8 % above the hair, cut at mid-chest, 35:45
  (1400x1800 digital + 35x45 mm print). When the photo ends higher, the head grows (up to
  80 %) instead of padding: the photo's own last row is never smeared down to fill the frame.
- **AI models as ONNX on onnxruntime (CPU), no torch.** onnxruntime is already a dependency
  (rembg), torch would add ~2 GB. GFPGAN 1.4 (Apache-2.0) and Real-ESRGAN x2 (BSD-3-Clause)
  exports from huggingface.co/facefusion/models-3.0.0, plus MediaPipe's multiclass selfie
  segmenter (Apache-2.0) for skin / hair / clothes. Downloaded by
  `scripts/download_models.py --studio` to F:\photo-one-models (PHOTOONE_STUDIO_MODELS),
  CRC-checked. Missing models: the step is skipped and the report says so.
- **GFPGAN is blended, not pasted:** weight 0.7 for a small face down to 0.35 for a large one,
  and only its fine detail is kept (the photo's own low frequencies: same skin tone, same
  person). Its mask fades to 0 inside the 512 template (a cut-off mask drew a line across the
  neck). **Real-ESRGAN** only on the head region and only when the crop enlarges the photo
  (x1.25+); at most 160 k source pixels (~8 s), skipped when shrinking to that budget would
  leave less than x1.3 real gain.
- **Retouch:** frequency separation on the segmenter's skin (fine pores kept, spots reduced,
  tone evened: not plastic), a brightness curve with a protected toe (a plain gamma turned
  black hair grey), face-shadow lift and a soft key light proportional to L*, CLAHE that fades
  out on dark hair and moves L* by at most 6, vibrance, whiter eye whites and teeth, gentle
  sharpening off the skin.
- **Looks are 3D LUTs built in code** (natural / bright / warm; default natural,
  STUDIO_LOOK), applied once per distinct 8-bit colour (fast, no 48 MB table).
- **The wall is generated:** light-grey-to-white radial gradient, gentle vignette, fine noise,
  a soft shadow behind the shoulders, light wrap on the outline, the photo's grain on the wall.
  Never a stock image.
- **Clean outline:** the passport "decontaminate" recolouring is skipped in studio mode (it
  painted flat patches into soft hair); instead old wall kept along the outline is removed by
  local colour, loose pieces and faint ghosts are dropped, and pixels on the outline lighter
  than the hair just inside are pulled to it (no grey halo).
- **Checks:** passport rules are ignored; only one_face can fail, eyes / sharpness / exposure /
  resolution are warnings. Previews (isnet mask) and final files (BiRefNet) get the same look.
- **Measured** (this laptop, CPU): portrait steps 20-30 s per photo on top of the background
  model; scripts/studio_lab.py prints each step and runs every photo in its own process (like
  the worker) so BiRefNet fits in memory.

### Camera guide for the final studio mode (same day)

- **Frame 35:45, oval for a head at 40 % of it** (API `studio.aspect`, `camera_head_pct`),
  the frame as tall as the camera frame allows (95 %): the head the guide asks for is ~38 % of
  a laptop webcam frame, which is how someone sitting at a normal laptop distance looks.
- **Distance limits are on the camera frame**, from the API: "move closer" only when the head
  is under 25 % of the frame height (never stricter than 0.7x the guide's head, for narrow
  phone frames), "move back" only over 60 % or when the hair top or chin is at the frame's
  edge. Centring is left/right only and lenient (the server places the head itself). No
  helper-distance sizing or preview zoom in studio mode; resolution stays a hint.

### Studio mode: 3:4 portrait, chest room, mode travels with the job (2026-12-11)

- **Why previews were square:** the worker decided studio mode from its OWN `DEMO_STUDIO`,
  which is not in `backend/.env`; only `demo_up.ps1 -Studio` sets it. A worker started any
  other way made normal passport photos (in-passport = 51 x 51 mm, head 80-85 %) while the
  API, and so the camera guide, was in studio mode. Now `jobs.enqueue` stamps
  `payload["studio"]` (look or null) with the queuing process's mode (the API's, for an
  upload) and the worker follows the stamp; `render_final` inherits the stamp of its photo's
  `process_photo` job, so the paid files match the preview. Unstamped (older) jobs fall back to
  the worker's setting.
- **Studio framing:** every document becomes a 3:4 portrait (1350 x 1800 / 30 x 40 mm), head
  (hair top to chin) 38-42 % aimed at 40, 8 % above the hair. If the photo ends too soon
  below the chin, the head is made larger (up to 80 %) instead of inventing a body: a
  too-close upload cannot become a chest portrait, so the camera has to get the distance right.
- **Camera distance:** "move closer" only under 20 % of the camera frame; "move back" over 50 %
  or when the frame below the chin cannot hold a portrait with the head at 42 %
  (`STUDIO_CAMERA_ROOM_PCT` = top of `STUDIO_HEAD_PCT`: 1.2 head heights below the chin), with
  the message "Sit back a little — show your shoulders and chest". Result on a 1280 x 720
  frame: a head of 22-40 % of the frame passes.
- **Black hair / neck fix:** `neat_hair`'s float32 blur gave alpha 1.0000001, and the grain
  step's `(1 - alpha) ** 0.5` turned that into NaN = black pixels over the hair and neck.
  Alpha is clipped to [0, 1] and the grain step uses `max(0, 1 - alpha)`.

### Studio mode simplified to three steps (2026-12-11)

- **Why:** the studio portrait (GFPGAN, Real-ESRGAN, segmenter, frequency-separation skin
  smoothing, LUT looks, generated wall) took 30-40 s per photo and the head-size crop zoomed in
  on photos that were already framed well. Customers want their own framing on white, fast.
- **Now** (`pipeline.process_document` with `studio` set, every document): (1) crop =
  `crop.studio_crop`: the photo's own framing, a 3:4 box as tall as the photo, face centred
  left-right (white padded in at a side if needed), no rotation, never zoomed; a photo
  narrower than 3:4 keeps its width and is cut in height with `STUDIO_TOP_MARGIN_PCT` above the
  hair. (2) The normal cut-out onto white. (3) The normal light finish (`engine/finish.py`:
  white balance, exposure, light sharpening) plus `STUDIO_CONTRAST` on the person only.
- **Checks:** head size and centring are the photo's own, so `head_height_pct` /
  `face_centred` are dropped per output in studio mode; no head-size guide lines in the report.
- **Removed:** `engine/portrait.py`, the retouch helpers in `engine/studio.py`, their config,
  `scripts/studio_lab.py` and `download_models.py --studio` (git history has them).
- **Measured** (latest upload, 1920 x 1080, laptop CPU, models warm): 7.4 s per job
  (background model 2.4 s, foreground 0.6 s, crop + white + finish + files + verify 2.0 s);
  was 36-44 s.

## Worker opts out of Windows power throttling (2026-12-12)
- **Problem:** in the demo, upload to preview took 60-84 s, but the same job took 6-9 s run
  by hand. Windows 11 decides per process whether to throttle it (EcoQoS: slow efficiency
  cores, low clock). On this laptop (i5-1335U), on battery, the worker's console window was
  never in front, so its engine process was throttled.
- **Evidence** (same photo, studio mode, models warm, launcher window behind VS Code):
  60.5-83.5 s with the system deciding (on battery). Opting the running processes out by hand
  gave 8.0-10.3 s. A worker in a window in front gave 8.5-9.1 s. After the fix: 5.5-8.5 s.
  Plugged in with the system deciding: 10.5-14.2 s.
- **Fix:** `app/worker.py full_speed()` calls `SetProcessInformation(ProcessPowerThrottling)`
  with "execution speed: not throttled" in the worker and in every engine process
  (`warm_models`, so a process re-made after a timeout gets it too). It is in the worker, not
  the launcher, so it holds however the worker is started (`demo_up.ps1`, a terminal, a
  service). Priority was Normal and unchanged, so raising it would not have helped.
  `WORKER_FULL_SPEED=false` gives the choice back to Windows (saves battery). It has no effect
  on other systems.

## Browser-only demo: the whole customer site as a static deploy (2026-12-12)
- **Update (same day):** the demo is now the whole customer site, not one `/try` page.
  - `npm run build:demo` builds every page with `VITE_DEMO=true` (`src/demo/mode.ts`,
    `vite.demo.config.ts`, merged from `vite.config.ts`).
  - The homepage and start page are the real ones. The start page skips order creation.
  - The camera page runs `src/try/DemoFlow.tsx`: the real camera page, then processing in the
    browser, then a result page with the downloads.
  - `api()` makes no requests in the demo: callers already handle "offline", which means an
    anonymous visitor, the built-in country list and the advertised price.
  - Server-only pages (pay, account, login, register, verify-email, orders, check, admin) render
    "Available in the full version" (`serverOnly()`).
  - `/try` redirects to `/start`.
  - A demo banner sits on every page: floating at the bottom on the homepage, whose header is
    fixed, and above the header elsewhere.
  - The normal build is unchanged: `DEMO` is a constant `false` there, and none of the demo code
    ends up in its bundles.
  The notes below on the engine still apply.
- **What:** a separate build of the frontend (`npm run build:demo` → `frontend/dist-demo`,
  `vite.demo.config.ts`) with one page, `/try`, that needs no server. It is deployed on
  Vercel (`frontend/vercel.json`). The full site and its build are unchanged.
- **Reuse, not a copy:**
  - The camera page takes an optional `demo` prop (rules, face tracker, what "Use this photo"
    does, header). Without it, it's the normal step 2.
  - The rules are `backend/engine/rules/*.json`, read by `import.meta.glob` at build time, with
    the same `studio` block the API sends in `DEMO_STUDIO` mode.
  - All demo numbers are in `src/try/config.ts`. The studio ones mirror `engine/config.py`
    `STUDIO_*`.
- **Cut-out:**
  - **Model:** MediaPipe's multiclass selfie segmenter (16 MB). Person = 1 − background, so hair,
    clothes and a head covering all count. Its 256 px mask would be blurry on a full photo, so:
  - **Person region:** the segmenter only sees the framed region, so the person is large in its
    input.
  - **Guided filter** (fast variant: coefficients at half size): it snaps the coarse mask to the
    photo's real edges.
  - **Edge-colour clean-up:** the colour is replaced by the nearby person colour,
    blur(I·α⁴)/blur(α⁴), so no grey wall rim stays on the white.
  - **Measured on the same webcam photo:** a grey-fringe share of 26.7 % against 28.5 % for the
    server's ISNet output.
- **Model loading:**
  - The 16 MB model downloads during the tips screen, with a progress bar, and is kept in Cache
    Storage, so a second visit is instant.
  - It falls back to the 0.25 MB selfie model if the download or creation fails, or if a test
    run takes over `slowSegmentMs`.
  - The face model loads when the page opens. A separate IMAGE-mode landmarker, warmed up in the
    background, measures the still photo: switching the live one's mode cost 2–3 s per photo.
- **Framing (decided with the user):**
  - Base: the server's `studio_crop` (own framing, 3:4, centred on the eyes).
  - Head under 40 %: zoom to 42 %, but keep at least 900 source px in the crop's height (at
    most 2× upscaling); otherwise a "move closer" hint.
  - Head over 45 %: no zoom out (there's no body below the photo to show), white only above and
    at the sides, and a "move back" hint.
  - Always about 8 % white above the hair.
- **Privacy:**
  - The photo never leaves the device. The built page has a CSP with `connect-src 'self'`.
  - The CSP also blocks MediaPipe tasks-vision 1.3.0's built-in usage logging. It posts the task
    name and timings, not images, to `odml.pa.googleapis.com` every 60 s, and has no option to
    turn it off.
  - CLAUDE.md rule 2 (watermark before payment) doesn't apply: there's no payment, and the
    unwatermarked photo is made on the user's own device.
- **Measured** (`npm run preview:demo`, Playwright, the user's 1920×1080 webcam photo):
  - **Laptop:** "Use this photo" → result in 1.2–1.3 s (face 0.2 s, segmentation 0.3 s,
    render 0.5 s).
  - **Emulated phone** (iPhone 13 screen, CPU slowed 4×, live camera): 6.2 s.
  - **Not yet tested** on a real iPhone or Android phone.

## Photo quality: phone camera app, full resolution, MODNet cut-out (2026-12-18)
- **Phones use the phone's own camera app by default.** "Take photo" is
  `<input type=file accept=image/* capture>`: front camera for a selfie, back camera for
  "Someone else".
  - The still comes back at full resolution with the phone's own processing (HDR, noise
    reduction, sharpening), which beats a frame of a `getUserMedia` video.
  - Before it: a tips card (face a window, camera at eye level, arm's length or 1.5 m, plain
    wall, no glasses).
  - The live guide stays as "Guided camera", and stays the default on laptops.
  - "Phone" is a touch-only screen, `(pointer: coarse) and (hover: none)`, not the
    user-agent string (`src/lib/device.ts`).
- **Every new photo is checked on the device straight away** (`camera/useQuickCheck.ts`):
  - Same face model and thresholds as the live guide, plus a framing check: head cut off =
    blocking; head under 15 % of the long side = "taken from far away" hint.
  - Each reason is shown in plain words, and Retake becomes the main button.
  - The full site still allows "Send it anyway", because the server's check is the one that
    counts.
- **Laptops get a QR code**: "Continue on your phone — better camera".
  - Made in the page (`qrcode-generator`, MIT), so there's no QR service and the CSP is kept.
  - Demo: the code opens the same camera page and document.
  - Full site: it opens the start page with the same document, and the phone starts its own
    order. A guest's order belongs to the session cookie in the laptop's browser, and guests
    have no password, so the order itself can't follow. That would need a short-lived
    hand-off token: not built, a security decision for later.
- **Full resolution, no recompression before processing**:
  - Photos are decoded once, full size, as an `ImageBitmap`. There's no canvas at full size,
    because 24 MP is over iOS Safari's 16.7 MP canvas limit.
  - Only face detection gets a 2048 px copy (landmarks are scaled back).
  - The crop is resampled once, straight to the output size.
  - Digital JPEG quality is 0.92 → 0.95.
  - HEIC is opened by the browser where it can (Safari), otherwise by `heic-to` (libheif,
    LGPL-3.0, its CSP-safe build). It's a lazy 0.8 MB (gzip) chunk, loaded only for a HEIC
    file. Worth noting at handover: LGPL is fine for a website, but it is LGPL.
- **Live guide oval on phones** is sized for arm's length: head about 40 % of the camera
  frame's long side (`LIVE.ovalPhone`). The long side is used so portrait and landscape need
  the same distance. Laptop sizes are unchanged.
- **Demo cut-out: MODNet, gated by MediaPipe** (`src/try/models.ts`, `matte.ts`):
  - **Model:** MODNet portrait matting (Apache-2.0), the fp32 ONNX export pinned to one
    Hugging Face revision, run by `onnxruntime-web` on WebGPU.
  - **Variants compared:** fp32 is 26 MB. The quantized one (6.6 MB) left holes in the face
    (mean edge error 0.34) and was slower on CPU. fp16 was 7× slower on the CPU path.
  - **The gate:** on a webcam photo, MODNet alone kept the sofa touching the shoulders. So
    MediaPipe's 0.25 MB selfie mask gates it: its confidence is ramped 0.3→0.7, widened by 1 %
    and softened by 0.5 % of the mask height, and alpha = min(MODNet, gate). A 2–3 % widening
    left a blurred patch; 1 % removed the sofa and kept the braid.
  - **Guided filter:** now at the full output resolution. The box blur's column pass was
    rewritten to walk the rows (the guided filter went from 779 to 314 ms at 1350×1800).
  - **No WebGPU:** MODNet on one WASM thread took 8.4 s on a laptop, so it isn't downloaded
    at all, and the earlier MediaPipe cut-out is used. Multi-threaded WASM would need
    cross-origin isolation (COOP/COEP headers): not done, because it could affect Google Fonts
    and the frame sequence. It's the next step if phones without WebGPU (iPhones before iOS 26)
    should get MODNet.
- **Measured** (`npm run preview:demo`, real Chrome on a laptop, one 1920×1080 webcam photo,
  two runs each, same conditions):
  - **Before** (MediaPipe multiclass): segment 0.75–0.88 s, render 1.6–1.8 s, about 3.2 s
    from "Use this photo" to the result. A grey sofa "ghost" by the jaw and the neck, and the
    braid cut off.
  - **After** (MODNet, WebGPU, test run 0.4–0.6 s): segment 1.1–1.2 s, render 2.0 s, about
    3.5 s. Decode and face detection mostly happen in the quick check, which ran earlier. A
    clean jaw line, the braid kept.
  - **Not yet tested** with a real iPhone or Android photo, or on a real phone.
