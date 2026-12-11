"""The engine step of a job, as one pure function: bytes + rule in, bytes + report out.

It runs in the worker's child process (see app/worker.py), so it takes and returns only plain,
picklable data and touches neither the database nor storage: the parent process saves the
results. That way a job killed for taking too long cannot leave half-written rows behind.
"""
from __future__ import annotations

import io
import json
from dataclasses import dataclass, field

from PIL import Image

from engine.checks import Check
from engine.image_io import load_image
from engine.pipeline import analyse, process_document
from engine.rules import Document

from app.services.watermark import make_preview

STUDIO_NOTICE = ("Studio photo (demo mode): your own framing on a white background. "
                 "Not valid for passports, visas or other official documents.")


def studio_strength() -> str | None:
    """The demo studio mode's name (engine config STUDIO_LOOK) when
    DEMO_STUDIO is on, else None (normal document photos). Only for jobs queued before jobs
    carried their mode (payload["studio"], see jobs.enqueue)."""
    from app.config import get_settings
    from engine import config as engine_config

    return engine_config.STUDIO_LOOK if get_settings().demo_studio else None

# Order subject -> the engine's age_group (which child relaxations of the rule apply).
AGE_GROUPS = {"adult": None, "child": "under_10", "infant": "under_1"}


@dataclass
class OutFile:
    kind: str            # "processed" | "print_sheet" | "preview_watermarked" | "debug"
    output_id: str       # rule output id ("print", "digital"), or "sheet"
    format: str          # "jpg" | "png" | "pdf"
    data: bytes = field(repr=False)
    width: int | None = None
    height: int | None = None


@dataclass
class EngineOutput:
    status: str                       # engine status: "final" | "preview" | "none"
    verdict: str                      # "pass" | "warn" | "fail"
    report: dict                      # customer-facing, stored in jobs.result
    checks: list[dict]                # every check, for validation_results rows
    files: list[OutFile]


def _jsonable(x):
    """json.dumps fallback for numpy numbers / tuples inside check values."""
    if hasattr(x, "item"):
        return x.item()
    if hasattr(x, "tolist"):
        return x.tolist()
    return str(x)


def to_json(x):
    return json.loads(json.dumps(x, default=_jsonable))


def customer_check(c: Check) -> dict:
    # CLAUDE.md rule 5 shape (+ level, since warnings matter to the customer too).
    return to_json({"id": c.id, "passed": c.passed, "level": c.level, "value": c.value,
                    "threshold": c.threshold, "message_for_user": c.message})


def _jpeg(rgb, quality: int = 85) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _eye_anchor(m: dict) -> tuple[float, float] | None:
    """Middle of the eyes as fractions of the output's size: where the watermark is centred.
    None when the face was not measured on this output (e.g. an uncropped output)."""
    if "eye_x" not in m or not m.get("width") or not m.get("height"):
        return None
    return m["eye_x"] / m["width"], m["eye_y"] / m["height"]


def head_guides(reports, height_pct: tuple[float, float]) -> dict[str, dict]:
    """Per output: the lines the customer can overlay on the preview ("Show head-size guides"),
    as fractions of the output's HEIGHT (0 = top edge, 1 = bottom), so they fit the preview at
    any size.

    The check is: (chin - head top) / height must be within height_pct [lo, hi] %. With the
    chin where it is, the head top must therefore lie between
        chin - hi%   (biggest allowed head: top_min)   and   chin - lo%   (smallest: top_max).
    "top" is the head top that was measured (crown or hair, as the rule says).
    reports: the engine's OutputReports; [lo, hi] is taken from each output's own
    head_height_pct check (exactly what was tested), else from the rule (height_pct)."""
    guides: dict[str, dict] = {}
    for rep in reports:
        m = rep.measured
        if "chin_y" not in m or "top_y" not in m or not m.get("height"):
            continue  # not cropped, or no face found on the output
        check = next((c for c in rep.checks if c.id == "head_height_pct"), None)
        lo, hi = check.threshold if check is not None else height_pct
        h = m["height"]
        chin = m["chin_y"] / h
        guides[rep.output_id] = {
            "top_min": round(chin - hi / 100, 4),
            "top_max": round(chin - lo / 100, 4),
            "top": round(m["top_y"] / h, 4),
            "chin": round(chin, 4),
        }
    return guides


def compute(original_jpeg: bytes, rule: dict, subject: str, watermark_text: str,
            preview_max_px: int, preview_quality: int, force_final: bool = False,
            studio: str | None = None) -> EngineOutput:
    """force_final: an admin approved this photo despite a FAIL verdict (with a note, audited).
    Then the deliverable files are made for engine status "preview" too. Never for "none":
    without outputs there is nothing to deliver.
    studio: the demo studio mode the JOB was queued with (jobs.enqueue), or None. Set: every
    document becomes a 3:4 studio photo (engine.pipeline.process_document)."""
    document = Document.model_validate(rule)
    image = load_image(original_jpeg)
    # = engine.pipeline.process(image, slug), but with the order's own rule version.
    # debug=True: also draws the check overlay the admin sees (cheap next to the analysis).
    result = process_document(analyse(image, studio=bool(studio)), document, debug=True,
                              age_group=AGE_GROUPS[subject], studio=studio)
    if studio:
        from engine.studio import studio_document
        document = studio_document(document)   # the report names the studio document

    files: list[OutFile] = []
    measured = {rep.output_id: rep.measured for rep in result.reports}
    # One watermarked preview per output, even for a failed photo: the customer sees what
    # went wrong. These are the only images the browser can get before payment.
    for r in result.outputs:
        data, w, h = make_preview(r.rgb, watermark_text, preview_max_px, preview_quality,
                                  anchor=_eye_anchor(measured.get(r.output_id, {})))
        files.append(OutFile("preview_watermarked", r.output_id, "jpg", data, w, h))
    # Admin-only overlay of every check (never served to customers).
    if "checks" in result.debug:
        dbg = result.debug["checks"]
        files.append(OutFile("debug", "checks", "jpg", _jpeg(dbg), dbg.shape[1], dbg.shape[0]))
    # Deliverable files only for a photo that passed (or a fail an admin approved): a failing
    # one is never sold on the engine's word alone.
    if result.status == "final" or (force_final and result.status == "preview"):
        for f in result.files:
            files.append(OutFile("processed", f.output_id, f.format, f.data, *f.size))
        if result.sheet is not None:
            sw, sh = result.sheet.rgb.shape[1], result.sheet.rgb.shape[0]
            files.append(OutFile("print_sheet", "sheet", "jpg", result.sheet.jpeg, sw, sh))
            files.append(OutFile("print_sheet", "sheet", "pdf", result.sheet.pdf, sw, sh))

    shown = result.quality + result.failures   # what the customer did / can fix
    verify = [c for rep in result.reports for c in rep.checks]
    report = {
        "status": result.status,
        "verdict": result.verdict,
        "document": document.slug,
        "checks": [customer_check(c) for c in shown],
        # each problem once, worst first in pipeline order (see ProcessResult.problems)
        "messages": [{"id": c.id, "level": c.level, "message_for_user": c.message}
                     for c in result.problems()],
        # Studio: no head-size rule, so no head-size guide lines.
        "guides": {} if studio else head_guides(result.reports, document.head.height_pct),
        # Demo studio mode: the customer must see that these photos are not for documents.
        "studio_notice": STUDIO_NOTICE if studio else None,
    }
    checks = [to_json(c.to_dict()) for c in shown + verify]
    return EngineOutput(result.status, result.verdict, report, checks, files)


@dataclass
class FinalOutput:
    """Result of compute_final: the deliverable files made with the final background model."""
    deliverable: bool                 # the files may replace the preview-model ones
    status: str
    verdict: str
    model: str
    files: list[OutFile]
    seconds: float


def compute_final(original_jpeg: bytes, rule: dict, subject: str, force_final: bool, model: str,
                  keep_loaded: bool = False, studio: str | None = None) -> FinalOutput:
    """The final (paid) files again, with the best background model (render_final job).

    Same pipeline as compute(), only the background model differs, so the crop can move by a
    few pixels (the hair top comes from the mask) and every verify check runs again on the
    new files. If the new result is not deliverable (the better mask changed a verdict to
    fail), the worker keeps the preview-model files: a paid customer always gets photos.
    keep_loaded=False frees the model afterwards (it holds several GB; see app/config.py).
    """
    import time

    from engine.background import release_bg_session

    t = time.perf_counter()
    document = Document.model_validate(rule)
    image = load_image(original_jpeg)
    try:
        result = process_document(analyse(image, model, studio=bool(studio)), document,
                                  age_group=AGE_GROUPS[subject], studio=studio)
    finally:
        if not keep_loaded:
            release_bg_session(model)
    files: list[OutFile] = []
    deliverable = result.status == "final" or (force_final and result.status == "preview")
    if deliverable:
        for f in result.files:
            files.append(OutFile("processed", f.output_id, f.format, f.data, *f.size))
        if result.sheet is not None:
            sw, sh = result.sheet.rgb.shape[1], result.sheet.rgb.shape[0]
            files.append(OutFile("print_sheet", "sheet", "jpg", result.sheet.jpeg, sw, sh))
            files.append(OutFile("print_sheet", "sheet", "pdf", result.sheet.pdf, sw, sh))
    return FinalOutput(deliverable, result.status, result.verdict, model, files,
                       round(time.perf_counter() - t, 1))
