# Country rule files

One JSON file per country. Each file holds one or more **documents**
(e.g. "Canada Passport" and "Canada Visitor Visa"). These are seed data:
on first run they are loaded into `document_rules.rule` (JSONB). After
that, the admin panel is the place to edit them.

## Document fields

| Field | Meaning |
|---|---|
| `slug` | Unique id, e.g. `ca-passport` |
| `doc_type` | `passport` \| `visa` \| `id_card` |
| `edits_allowed` | `true`: background replacement, white balance, mild exposure fixes allowed. `false`: crop/resize only; the real background is **checked**, not replaced (US, UK, Canada until confirmed). |
| `outfit_change_allowed` | Whether changing the customer's outfit is allowed for this document. `false` in every file until decided per country. |
| `background.target` | Hex colour used when replacing the background |
| `background.accepted` | Colour families accepted when checking an original background |
| `head.top` | `hair` = measure to top of hair; `crown` = natural top of skull (hair may exceed it) |
| `head.height_pct` | Allowed head height as % of the output height (engine uses this) |
| `head.height_mm` | Official mm range when the source gives one (for reference / print) |
| `head.allow_hair_crop` | Hair may run past the top edge if the head is the right size |
| `head.eye_line_pct` | Optional `[min, max]`: eye-line height above the bottom edge, % of output height. Checked only when set (`null`/absent = not checked). |
| `expression` | `smile_allowed`, `teeth_visible`, `mouth_closed` |
| `glasses` | `not_allowed` \| `if_necessary` (no tint, no glare, frames clear of eyes) |
| `head_covering` | `religious_or_medical` — face from chin to forehead and both edges must be visible |
| `recency_months` | How recent the photo must be (shown to the customer) |
| `children` | Relaxations for `under_10` / `under_6` / `under_1` |
| `outputs[]` | Files to produce. `crop: false` = keep full head-shoulders-upper-body (UK digital). |
| `customer_tips[]` | Shown on the guidelines screen before capture |
| `sources[]` | Official pages used, with the date checked |
| `to_confirm[]` | Open questions. Non-empty → `needs_confirmation = true` in the DB |
| `quality_overrides` | Optional `{name: number}`: replaces quality-check limits from `engine/config.py` `QUALITY` for this document only, e.g. `{"yaw_max_deg": 5}`. An unknown name is an error. |

`height_pct` = `height_mm / output height_mm × 100`, rounded to 1 decimal.

## Validation
The API validates every file at startup (`engine/rules.py`) and refuses to start if one is
wrong. Unknown fields are errors. It also checks that `height_pct` is 0–100 with min < max,
that `height_mm` matches `height_pct` within 0.2 for each print output, and that
`edits_allowed: false` documents have `background.target: null`, and that every `quality_overrides` key exists in `config.QUALITY`. To check the files without
starting the server: `python -c "from engine.rules import load_rules; print(len(load_rules()))"`
(run from `backend/`).
