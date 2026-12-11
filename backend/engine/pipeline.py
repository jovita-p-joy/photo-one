"""The whole engine for one photo and one document: measure -> background -> crop -> export
-> verify -> print sheet -> quality checks (verdict pass/warn/fail; a failed photo's files
are still made but marked status "preview", never "final").

    analyse(image)                    face, background mask, head top: the slow part (~3 s).
                                      It does not depend on the document, so it runs once
                                      even when several documents are made from one photo.
    process_document(analysis, doc)   per document: background (replaced only when
                                      edits_allowed), crop, export, verify, print sheet.
    process(image, document_slug)     both, for one document.

VERIFY: every output is measured again from its encoded file (decoded, landmarks re-run),
not from our own numbers, so a mistake in the crop maths or the resize cannot slip through.

Pure engine code: returns bytes and reports; only the CLI/scripts write files.
"""
from __future__ import annotations

import io
import time
from dataclasses import dataclass, field, replace
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image

from engine import config
from engine.background import BackgroundResult, composite, estimate_foreground, parse_hex, remove_background
from engine.checks import Check, all_passed, run_checks, verdict
from engine.crop import CropFailure, CropPlan, apply_crop, compute_crop
from engine.export import FileSizeError, Rendered, byte_limits, render_output, render_uncropped
from engine.face import FaceMeasurement, measure_face, refine_face
from engine.finish import finish_source, sharpen_output
from engine.head import HeadTop, crown_point, hair_top, measure_head_top
from engine.image_io import load_image
from engine.rules import Document, Output, load_rules
from engine.sheet import Sheet, make_sheet

# Customer messages for verify failures. These mean our processing did not produce a valid
# photo (not something the customer did wrong in an obvious way), so they ask for a retake.
RETAKE = "We could not make a valid photo from this picture. Please retake it facing the camera, with your whole head and shoulders in the frame."


@dataclass
class Analysis:
    """Everything measured on the source photo that does not depend on the document."""
    image: np.ndarray = field(repr=False)
    face: FaceMeasurement
    bg: BackgroundResult | None = None            # None when no face was found
    foreground: np.ndarray | None = field(default=None, repr=False)  # spill-fixed colours, 0-1
    head: HeadTop | None = None
    timing_ms: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        f = self.face.face
        return {
            "image_size": [self.face.image_width, self.face.image_height],
            "face_count": self.face.face_count,
            "roll_deg": f.pose.roll if f else None,
            "head": self.head.to_dict() if self.head else None,
            "background": {"model": self.bg.model, "flags": self.bg.flags.to_dict()} if self.bg else None,
            "timing_ms": self.timing_ms,
        }


@dataclass
class OutputReport:
    output_id: str
    kind: str
    cropped: bool
    plan: dict | None
    checks: list[Check]
    measured: dict                                 # numbers the checks were made from

    def to_dict(self) -> dict:
        return {"output_id": self.output_id, "kind": self.kind, "cropped": self.cropped,
                "plan": self.plan, "passed": all_passed(self.checks),
                "checks": [c.to_dict() for c in self.checks], "measured": self.measured}


@dataclass
class ProcessResult:
    """ok / status / verdict:
    - verified: every output was made and every verify check passed (the files are right).
    - verdict:  worst level over the quality checks, crop refusals and verify checks.
    - status:   "final"   files made and verdict is pass or warn: may be delivered;
                "preview" files made but verdict is fail: shown watermarked to explain the
                          problem, never delivered as the customer's photo;
                "none"    no files could be made (no face, crop refused, size impossible).
    - ok:       status == "final".
    """
    document_slug: str
    ok: bool
    failures: list[Check]                          # why nothing was produced (crop / size / face)
    outputs: list[Rendered] = field(default_factory=list)
    reports: list[OutputReport] = field(default_factory=list)
    sheet: Sheet | None = None
    analysis: dict = field(default_factory=dict)
    debug: dict[str, np.ndarray] = field(default_factory=dict, repr=False)  # name -> overlay image
    verified: bool = False
    quality: list[Check] = field(default_factory=list)
    verdict: str = "fail"
    status: str = "none"
    finish: dict | None = None                     # studio finish report (edits_allowed documents)
    studio: str | None = None                      # demo studio look, None = normal document

    @property
    def files(self):
        return [f for r in self.outputs for f in r.files]

    def problems(self) -> list[Check]:
        """Every warn/fail check, ONCE per check id: the same problem is found for each
        output (e.g. crop_space_top for print and digital, one_face in every verify) but the
        customer should read it once. Order: quality checks, crop refusals, verify checks;
        the first one with an id is kept, upgraded to the worst level seen for that id."""
        seen: dict[str, Check] = {}
        for c in self.quality + self.failures + [c for r in self.reports for c in r.checks]:
            if c.level == "pass":
                continue
            prev = seen.get(c.id)
            if prev is None:
                seen[c.id] = c
            elif prev.level == "warn" and c.level == "fail":
                seen[c.id] = Check(prev.id, "fail", prev.value, prev.threshold, prev.message)
        return list(seen.values())

    def report(self) -> dict:
        """JSON-ready summary: input measurements, files, and every check with its numbers."""
        return {
            "document": self.document_slug,
            "ok": self.ok,
            "status": self.status,
            "verdict": self.verdict,
            "checks": [c.to_dict() for c in self.quality],
            # what to tell the customer: each problem once (see problems())
            "messages": [{"id": c.id, "level": c.level, "message": c.message} for c in self.problems()],
            "verified": self.verified,
            "failures": [c.to_dict() for c in self.failures],
            "input": self.analysis,
            "files": [f.to_dict() for f in self.files],
            "outputs": [r.to_dict() for r in self.reports],
            "sheet": self.sheet.to_dict() if self.sheet else None,
            "finish": self.finish,
            # Demo studio look: framing and retouch are NOT valid for official documents.
            "studio": self.studio,
        }


# ------------------------------------------------------------------ rules lookup


@lru_cache(maxsize=1)
def documents_from_disk() -> dict[str, Document]:
    return load_rules()


def get_document(slug: str) -> Document:
    """The API registry if it was initialised (app start-up), else the rule files on disk
    (CLI, scripts, tests). Raises KeyError for an unknown slug."""
    from engine import rules

    try:
        return rules.get_document(slug)
    except RuntimeError:  # registry not loaded: we are not inside the API
        return documents_from_disk()[slug]


# ------------------------------------------------------------------ analyse


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def analyse(image: np.ndarray, model: str | None = None, studio: bool = False) -> Analysis:
    """Face, background mask and head top for an RGB photo.

    The background model runs even if the document will not allow edits: the hair-top rule
    (e.g. US: "top of the hair") needs the person mask to find the top of the head.
    studio: the demo studio portrait is coming (it needs the mask down to mid-chest).
    """
    timing: dict[str, float] = {}
    t = time.perf_counter()
    face = measure_face(image)
    if config.FACE_REFINE:
        face = refine_face(image, face)  # second pass on a portrait crop: chin placed better
    timing["face"] = _ms(t)
    if face.face is None:
        return Analysis(image, face, timing_ms=timing)
    t = time.perf_counter()
    bg = remove_background(image, face, model, studio)
    timing["background"] = _ms(t)
    t = time.perf_counter()
    # Studio: no decontaminate() recolouring (it paints flat patches into soft hair; the
    # portrait step removes old wall from the outline itself, portrait.remove_old_wall).
    fg = estimate_foreground(image, bg.alpha, bg.crop_box, None if studio else face.face)
    timing["foreground"] = _ms(t)
    head = measure_head_top(bg.alpha, face.face)
    return Analysis(image, face, bg, fg, head, timing)


# ------------------------------------------------------------------ verify


def _decode(data: bytes) -> np.ndarray:
    return load_image(data)


def _file_checks(rendered: Rendered, output: Output) -> list[Check]:
    """Pixel size, DPI tag and file size, read back from each encoded file."""
    checks: list[Check] = []
    min_b, max_b = byte_limits(output)
    for f in rendered.files:
        img = Image.open(io.BytesIO(f.data))
        size = list(img.size)
        if output.crop:
            want = list(output.pixel_size())
            checks.append(Check.from_bool(f"{f.filename}:pixel_size", size == want, size, want, RETAKE))
        else:
            mins = list(output.pixel_size())
            ok = size[0] >= mins[0] and size[1] >= mins[1]
            checks.append(Check.from_bool(f"{f.filename}:min_pixel_size", ok, size, mins, RETAKE))
        if output.kind == "print":
            dpi = [round(v) for v in img.info.get("dpi", (0, 0))]
            checks.append(Check.from_bool(f"{f.filename}:dpi", dpi == [output.dpi] * 2, dpi, output.dpi, RETAKE))
        if f.format == "jpg" and (min_b or max_b):
            n = len(f.data)
            ok = (min_b is None or n >= min_b) and (max_b is None or n <= max_b)
            checks.append(Check.from_bool(f"{f.filename}:file_size_bytes", ok, n, [min_b, max_b], RETAKE))
    return checks


def _verify(rendered: Rendered, output: Output, document: Document, alpha_out: np.ndarray | None,
            source_size: tuple[int, int]) -> tuple[list[Check], dict]:
    """Measure the output again, from its own file. Returns (checks, measured numbers)."""
    checks = _file_checks(rendered, output)
    # Face checks on the first file (JPEG if there is one: the lossy file is the harder test).
    first = rendered.files[0]
    rgb = _decode(first.data)
    h, w = rgb.shape[:2]
    m = measure_face(rgb)
    measured: dict = {"file": first.filename, "face_count": m.face_count, "width": w, "height": h}
    checks.append(Check.from_bool("one_face", m.face_count == 1, m.face_count, 1, RETAKE))
    if m.face is None:
        return checks, measured

    if not output.crop:
        # Not cropped: the photo's shape must be the source's (only scaled, never cut).
        src_aspect, out_aspect = source_size[0] / source_size[1], w / h
        ok = abs(out_aspect - src_aspect) <= 0.005 * src_aspect
        checks.append(Check.from_bool("not_cropped", ok, round(out_aspect, 4), round(src_aspect, 4), RETAKE))
        return checks, measured

    kp = m.face.key_points
    eye_x, eye_y = (kp.left_eye.x + kp.right_eye.x) / 2, (kp.left_eye.y + kp.right_eye.y) / 2
    chin_y = kp.chin.y
    top_source = "crown_estimate"
    top_y = crown_point(m.face)[1]
    if document.head.top == "hair" and alpha_out is not None:
        hair = hair_top(alpha_out, m.face)    # the same mask, cropped and resized like the photo
        if hair is not None:
            top_y, top_source = float(hair), "hair_top"
    head_pct = (chin_y - top_y) / h * 100
    lo, hi = document.head.height_pct
    head_ok = lo <= head_pct <= hi
    checks.append(Check.from_bool("head_height_pct", head_ok, round(head_pct, 2), [lo, hi], RETAKE))
    off_centre = abs(eye_x - w / 2) / w
    checks.append(Check.from_bool("face_centred", off_centre <= config.VERIFY_CENTRE_TOL, round(off_centre, 4),
                        config.VERIFY_CENTRE_TOL, RETAKE))
    measured.update(top_y=top_y, chin_y=chin_y, eye_y=eye_y, eye_x=eye_x, head_pct=head_pct,
                    top_source=top_source, head_ok=head_ok, roll_deg=m.face.pose.roll)
    # Face outline vs the output's sides, in face widths (head_touches_side: face = fail).
    xs = [p[0] for p in m.face.landmarks]
    measured["face_side_gap"] = round(min(min(xs), w - max(xs)) / max(m.face.box.width, 1e-6), 4)
    if alpha_out is not None:
        measured["head_side_touch"] = head_side_touch(alpha_out, top_y, eye_y, chin_y)
    return checks, measured


def head_side_touch(alpha_out: np.ndarray, top_y: float, eye_y: float, chin_y: float) -> dict[str, float]:
    """Share of the head's rows (in the OUTPUT) where the person mask (alpha > 0.5) reaches
    the left / right edge of the output.

    The head's width is not controlled by the crop (it scales by head HEIGHT), so wide hair,
    a bun or a turned head can run past the side edges. Measured on the output's own mask,
    so it covers hair and ears (the face landmarks do not).
    Rows: head top down to HEAD_SIDE_ROWS_BELOW_EYES of the eye-to-chin distance below the
    eye line (1.0 = the chin). Hair below the chin and the shoulders are ignored: they are
    meant to reach the sides. Thin wisps are mostly alpha < 0.5, and the check only fails
    when contact covers more than head_side_touch_max of these rows.
    """
    h, w = alpha_out.shape
    y_end = eye_y + config.HEAD_SIDE_ROWS_BELOW_EYES * (chin_y - eye_y)
    y0, y1 = max(0, int(round(top_y))), min(h, int(round(y_end)))
    if y1 <= y0:
        return {"left": 0.0, "right": 0.0}
    k = max(1, int(round(config.HEAD_SIDE_EDGE_FRAC * w)))   # edge strip width, px
    fg = alpha_out[y0:y1] > config.MASK_THRESHOLD
    return {"left": round(float(fg[:, :k].any(axis=1).mean()), 4),
            "right": round(float(fg[:, w - k:].any(axis=1).mean()), 4)}


# ------------------------------------------------------------------ per document


def finishing(document: Document) -> bool:
    """The studio finish (engine/finish.py) runs only where the rules allow edits and a new
    background is put in: never on CA / GB / US photos, which must stay as taken."""
    return config.FINISH_ENABLED and document.edits_allowed and bool(document.background.target)


def source_for(analysis: Analysis, document: Document) -> tuple[np.ndarray, tuple[int, int, int], dict | None]:
    """The pixels the outputs are cut from, the colour used for padding, and the studio
    finish report (None when there is no finish).

    edits_allowed: the person composited onto background.target (with the studio finish).
    not allowed: the original photo, untouched (padding never happens: crop refuses).
    """
    if document.edits_allowed and document.background.target:
        target = document.background.target
        if finishing(document):
            src, rep = finish_source(analysis.image, analysis.bg.alpha, analysis.foreground,
                                     analysis.face.face, analysis.bg.crop_box, target)
            return src, parse_hex(target), rep.to_dict()
        return composite(analysis.image, analysis.bg.alpha, analysis.foreground, target), parse_hex(target), None
    return analysis.image, (0, 0, 0), None


def _finish(result: ProcessResult, analysis: Analysis, document: Document, plans: list[CropPlan],
            age_group: str | None, debug: bool, refused_scales: list[float] | None = None) -> ProcessResult:
    """Quality checks, verdict and status (see ProcessResult).

    refused_scales: the scale each REFUSED crop would have used. The resolution check counts
    them too, so a low-resolution photo whose crop is refused hears both reasons at once.
    """
    scales = [p.scale for p in plans] + list(refused_scales or [])
    first = next((r for r in result.reports if r.cropped and "head_pct" in r.measured), None)
    # Worst side contact over every cropped output (outputs of one document can differ in
    # aspect ratio, so one may touch where another does not).
    touches = [r.measured["head_side_touch"] for r in result.reports if "head_side_touch" in r.measured]
    side_touch = ({s: max(t[s] for t in touches) for s in ("left", "right")} if touches else None)
    gaps = [r.measured["face_side_gap"] for r in result.reports if "face_side_gap" in r.measured]
    result.quality = run_checks(
        analysis, document,
        upscale=max(scales, default=None),
        measured=first.measured if first else None,
        crop_box=plans[0].box if plans else None,
        age_group=age_group,
        side_touch=side_touch,
        face_side_gap=min(gaps) if gaps else None,
    )
    if result.studio:
        result.quality = studio_checks(result.quality)
    verify_checks = [c for r in result.reports for c in r.checks]
    result.verdict = verdict(result.quality + result.failures + verify_checks)
    if not result.outputs:
        result.status = "none"
    else:
        result.status = "preview" if result.verdict == "fail" else "final"
    result.ok = result.status == "final"
    if debug:
        from engine.debug import draw_checks_debug

        photo = result.outputs[0].rgb if result.outputs else analysis.image
        result.debug["checks"] = draw_checks_debug(photo, result.quality, result.verdict, result.status)
    return result


def process_document(analysis: Analysis, document: Document, debug: bool = False,
                     age_group: str | None = None, studio: str | None = None) -> ProcessResult:
    """All outputs, verify report, print sheet and quality checks for one document.

    studio: None, or a demo studio look ("natural" / "bright" / "warm"): the studio portrait
    (engine/portrait.py) instead of the document photo. See process_studio.

    age_group: None (adult) or "under_10" / "under_6" / "under_1": applies the document's
    child relaxations to the quality checks.
    A failed quality verdict does NOT stop the files being made: they are marked "preview".
    """
    if studio:
        return process_studio(analysis, document, studio, debug, age_group)
    result = ProcessResult(document.slug, ok=False, failures=[], analysis=analysis.to_dict())
    plans: list[CropPlan] = []
    refused_scales: list[float] = []
    if analysis.face.face is None:
        result.failures.append(Check.from_bool("face_found", False, 0, 1, analysis.face.reason or RETAKE))
        return _finish(result, analysis, document, plans, age_group, debug)

    src, pad_rgb, result.finish = source_for(analysis, document)
    source_size = (src.shape[1], src.shape[0])
    for output in document.outputs:
        alpha_out = None
        plan = None
        try:
            if output.crop:
                plan = compute_crop(analysis.face, analysis.head, document, output)
                if isinstance(plan, CropFailure):
                    result.failures.extend(plan.checks)
                    if plan.scale is not None:
                        refused_scales.append(plan.scale)
                    continue
                plans.append(plan)
                # The mask goes through the same crop + resize, so verify can find the hair
                # top in the output with the output's own landmarks (and the finish knows
                # where the background is).
                a = apply_crop(analysis.bg.alpha, plan, 0.0, interpolation=cv2.INTER_LINEAR)
                alpha_out = cv2.resize(a, plan.out_size, interpolation=cv2.INTER_LINEAR)
                after = None
                if result.finish is not None:
                    # Bind this output's mask now (a lambda would see the loop's last one).
                    after = (lambda rgb, m=alpha_out: sharpen_output(rgb, m, pad_rgb))
                rendered = render_output(apply_crop(src, plan, pad_rgb), output, after)
            else:
                rendered = render_uncropped(src, output)
        except FileSizeError as e:
            result.failures.append(Check.from_bool(f"{output.id}:file_size", False, str(e),
                                         [output.min_kb, output.max_kb], RETAKE))
            continue
        checks, measured = _verify(rendered, output, document, alpha_out, source_size)
        result.outputs.append(rendered)
        result.reports.append(OutputReport(output.id, output.kind, output.crop,
                                           plan.to_dict() if plan else None, checks, measured))
        if debug and "head_pct" in measured:
            from engine.debug import draw_output_debug

            result.debug[output.id] = draw_output_debug(rendered.rgb, measured, document.head.height_pct)

    if result.failures:
        # A document is all or nothing: a customer cannot use half of it.
        result.outputs.clear()
        return _finish(result, analysis, document, plans, age_group, debug, refused_scales)

    prints = [(o, r) for o in document.outputs for r in result.outputs if r.output_id == o.id and o.kind == "print"]
    if prints:
        out, rendered = prints[0]
        result.sheet = make_sheet(rendered.rgb, out, document)
    result.verified = all(all_passed(r.checks) for r in result.reports)
    return _finish(result, analysis, document, plans, age_group, debug)


def studio_checks(checks: list[Check]) -> list[Check]:
    """Studio mode: the passport rules do not apply. Only the checks in STUDIO_CHECKS are kept,
    and only those in STUDIO_CHECKS_FAIL may fail; the others become warnings."""
    out = []
    for c in checks:
        if c.id not in config.STUDIO_CHECKS:
            continue
        if c.level == "fail" and c.id not in config.STUDIO_CHECKS_FAIL:
            c = replace(c, level="warn")
        out.append(c)
    return out


def process_studio(analysis: Analysis, document: Document, look: str, debug: bool = False,
                   age_group: str | None = None) -> ProcessResult:
    """The demo studio portrait for one photo: the studio crop (studio.studio_document), the
    portrait made ONCE at the largest output's size (engine/portrait.py), then each output
    resized from it and verified like any output. Passport rules do not apply (studio_checks).
    The background step must have run with studio=True (analyse), so the mask reaches the chest.
    """
    from engine.portrait import look_lut, make_portrait
    from engine.studio import studio_document

    look_lut(look)                                    # unknown look: error now, not mid-way
    document = studio_document(document)
    result = ProcessResult(document.slug, ok=False, failures=[], analysis=analysis.to_dict())
    result.studio = look
    if analysis.face.face is None:
        result.failures.append(Check.from_bool("face_found", False, 0, 1, analysis.face.reason or RETAKE))
        return _finish(result, analysis, document, [], age_group, debug)

    biggest = max(document.outputs, key=lambda o: o.pixel_size()[1])
    plan = compute_crop(analysis.face, analysis.head, document, biggest)
    # Edits are allowed in studio mode, so the crop is never refused (it pads instead).
    portrait, alpha, rep = make_portrait(analysis.image, analysis.bg.alpha, analysis.foreground,
                                         analysis.face.face, plan, biggest.pixel_size(), look)
    result.finish = {"studio": rep}
    plans = [plan]
    for output in document.outputs:
        size = output.pixel_size()
        alpha_out = cv2.resize(alpha, size, interpolation=cv2.INTER_AREA)
        try:
            rendered = render_output(portrait, output)
        except FileSizeError as e:
            result.failures.append(Check.from_bool(f"{output.id}:file_size", False, str(e),
                                                   [output.min_kb, output.max_kb], RETAKE))
            continue
        checks, measured = _verify(rendered, output, document, alpha_out, (portrait.shape[1], portrait.shape[0]))
        result.outputs.append(rendered)
        result.reports.append(OutputReport(output.id, output.kind, output.crop, plan.to_dict(), checks, measured))
        if debug and "head_pct" in measured:
            from engine.debug import draw_output_debug

            result.debug[output.id] = draw_output_debug(rendered.rgb, measured, document.head.height_pct)
    if result.failures:
        result.outputs.clear()
        return _finish(result, analysis, document, plans, age_group, debug)
    prints = [(o, r) for o in document.outputs for r in result.outputs if r.output_id == o.id and o.kind == "print"]
    if prints:
        out, rendered = prints[0]
        result.sheet = make_sheet(rendered.rgb, out, document)
    result.verified = all(all_passed(r.checks) for r in result.reports)
    return _finish(result, analysis, document, plans, age_group, debug)


def process(image, document_slug: str, debug: bool = False, model: str | None = None,
            age_group: str | None = None) -> ProcessResult:
    """One photo (RGB array, path or bytes) -> one document's files and report."""
    document = get_document(document_slug)
    if not isinstance(image, np.ndarray):
        image = load_image(image)
    return process_document(analyse(image, model), document, debug=debug, age_group=age_group)
