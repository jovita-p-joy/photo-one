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


def compute(original_jpeg: bytes, rule: dict, subject: str, watermark_text: str,
            preview_max_px: int, preview_quality: int, force_final: bool = False) -> EngineOutput:
    """force_final: an admin approved this photo despite a FAIL verdict (with a note, audited).
    Then the deliverable files are made for engine status "preview" too. Never for "none":
    without outputs there is nothing to deliver."""
    document = Document.model_validate(rule)
    image = load_image(original_jpeg)
    # = engine.pipeline.process(image, slug), but with the order's own rule version.
    # debug=True: also draws the check overlay the admin sees (cheap next to the analysis).
    result = process_document(analyse(image), document, debug=True, age_group=AGE_GROUPS[subject])

    files: list[OutFile] = []
    # One watermarked preview per output, even for a failed photo: the customer sees what
    # went wrong. These are the only images the browser can get before payment.
    for r in result.outputs:
        data, w, h = make_preview(r.rgb, watermark_text, preview_max_px, preview_quality)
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
    }
    checks = [to_json(c.to_dict()) for c in shown + verify]
    return EngineOutput(result.status, result.verdict, report, checks, files)
