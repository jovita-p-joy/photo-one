r"""Accuracy report: every labelled photo against one document per group -> eval\report.html.

From backend\:
    python scripts\make_variants.py        (once, or after changing the base photos)
    python scripts\accuracy_report.py      [--edits-doc eu-schengen-visa] [--no-edits-doc us-passport]
    start eval\report.html

Labels: eval\labels.csv (real photos in eval\photos) and eval\variants\labels.csv (synthetic,
made by make_variants.py). Columns: photo, edits_verdict, edits_failed, no_edits_verdict,
no_edits_failed, note, and optionally edits_warned / no_edits_warned (checks expected to WARN,
not fail). "edits" = a document with edits_allowed true, "no_edits" = false.

It only REPORTS. It never changes a threshold: you read the mismatches (measured value next
to the threshold) and decide what to tune in engine/config.py. See DECISIONS.md, part 6.

How a result is scored:
- Verdict: expected "pass" matches an actual pass OR warn (a warned photo is still usable).
- Per check id, for each photo x document: true pass, true fail, FALSE FAIL (the check failed
  but should not have: a good photo rejected for that reason) or MISSED FAIL (it should have
  failed but did not, or never ran). For a check expected to WARN: true warn, missed warn (it
  passed or never ran), or false fail (it failed).
- Check ids are normalised: crop_space_top/left/right -> crop_space, and the file / output
  prefix of verify ids is dropped ("x.jpg:pixel_size" -> "pixel_size").
False fails are shown first and in red: telling a customer with a good photo to retake is
the worst error (see DECISIONS.md).
"""
from __future__ import annotations

import argparse
import base64
import csv
import html
import io
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))  # so `engine` imports work when run as a script

EVAL = BACKEND / "eval"
LABEL_SOURCES = [(EVAL / "labels.csv", EVAL / "photos"), (EVAL / "variants" / "labels.csv", EVAL / "variants")]
GROUPS = ("edits", "no_edits")
# "Customer cost" = FALSE_FAIL_WEIGHT x false fails + missed fails: one number to compare two
# runs, weighted because a rejected good photo hurts a customer more than a missed defect.
FALSE_FAIL_WEIGHT = 3
THUMB_WIDTH = 800       # px: embedded image width (shown small, enlarged on click)


# ------------------------------------------------------------------ scoring (pure, tested)


def normalise_id(check_id: str) -> str:
    """'print:file_size' -> 'file_size', 'crop_space_left' -> 'crop_space'."""
    cid = check_id.rsplit(":", 1)[-1]
    return "crop_space" if cid.startswith("crop_space") else cid


def actual_checks(checks) -> dict:
    """Normalised id -> the worst Check with that id (pass checks kept too, so a missed fail
    can show what was measured). On a tie the first one is kept."""
    order = {"pass": 0, "warn": 1, "fail": 2}
    out: dict = {}
    for c in checks:
        nid = normalise_id(c.id)
        if nid not in out or order[c.level] > order[out[nid].level]:
            out[nid] = c
    return out


def simple_verdict(level: str) -> str:
    """Engine verdict pass/warn/fail -> label verdict pass/fail (warn = usable)."""
    return "fail" if level == "fail" else "pass"


def classify(expected_failed: set[str], actual: dict, expected_warned: set[str] = frozenset()) -> dict[str, str]:
    """Check id -> true_pass / true_fail / false_fail / missed_fail / true_warn / missed_warn,
    for every id that ran or was expected to fail or warn."""
    out = {}
    for cid in sorted(expected_failed | set(expected_warned) | set(actual)):
        failed = cid in actual and actual[cid].level == "fail"
        if cid in expected_warned and cid not in expected_failed:
            warned = cid in actual and actual[cid].level == "warn"
            out[cid] = "false_fail" if failed else "true_warn" if warned else "missed_warn"
        elif cid in expected_failed:
            out[cid] = "true_fail" if failed else "missed_fail"
        else:
            out[cid] = "false_fail" if failed else "true_pass"
    return out


def read_labels(path: Path, folder: Path) -> list[dict]:
    """Label rows with "path" (photo file) added; empty list if the file does not exist."""
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return [{**row, "path": folder / row["photo"]} for row in csv.DictReader(f)]


# ------------------------------------------------------------------ running


@dataclass
class Run:
    """One photo x one document."""
    photo: str
    group: str
    doc: str
    note: str
    expected_verdict: str
    expected_failed: set[str]
    expected_warned: set[str] = field(default_factory=set)
    actual_verdict: str = "fail"        # pass / warn / fail (engine)
    actual: dict = field(default_factory=dict)
    outcomes: dict[str, str] = field(default_factory=dict)
    debug_b64: str = ""
    ms: float = 0.0

    @property
    def verdict_ok(self) -> bool:
        return simple_verdict(self.actual_verdict) == self.expected_verdict

    @property
    def good_rejected(self) -> bool:
        return self.expected_verdict == "pass" and simple_verdict(self.actual_verdict) == "fail"

    @property
    def failed_ids(self) -> list[str]:
        return [k for k, c in self.actual.items() if c.level == "fail"]

    @property
    def warned_ids(self) -> list[str]:
        return [k for k, c in self.actual.items() if c.level == "warn"]

    @property
    def mismatch(self) -> bool:
        return not self.verdict_ok or any(o in WRONG for o in self.outcomes.values())


def jpeg_b64(rgb, width: int = THUMB_WIDTH) -> str:
    from PIL import Image

    img = Image.fromarray(rgb)
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def edge_score(analysis, doc) -> dict | None:
    """Edge-quality numbers (engine/edge_quality.py) of the cut-out on the edits document's
    target colour; None if there is no cut-out. A metric only: no verdict depends on it."""
    from engine.edge_quality import measure

    target = doc.background.target
    if analysis.bg is None or not target:
        return None
    q, _ = measure(analysis.image, analysis.bg.alpha, analysis.foreground, target,
                   analysis.face.face, analysis.bg.crop_box)
    return q.to_dict()


def run_all(rows: list[dict], docs: dict[str, object]):
    """Analyse each photo once, then process it for each group's document."""
    from engine.image_io import load_image
    from engine.pipeline import analyse, process_document

    photos, runs = [], []
    for row in rows:
        if not row["path"].exists():
            print(f"skip {row['photo']}: file not found ({row['path']})", file=sys.stderr)
            continue
        image = load_image(row["path"])
        t = time.perf_counter()
        analysis = analyse(image)
        analyse_ms = (time.perf_counter() - t) * 1000
        photo = {"name": row["photo"], "note": row["note"], "thumb": jpeg_b64(image),
                 "analyse_ms": analyse_ms, "runs": [], "edge": edge_score(analysis, docs["edits"])}
        for group in GROUPS:
            doc = docs[group]
            t = time.perf_counter()
            r = process_document(analysis, doc, debug=True)
            ms = (time.perf_counter() - t) * 1000
            verify = [c for rep in r.reports for c in rep.checks]
            run = Run(row["photo"], group, doc.slug, row["note"],
                      row[f"{group}_verdict"].strip(), set(row[f"{group}_failed"].split()),
                      expected_warned=set((row.get(f"{group}_warned") or "").split()),
                      actual_verdict=r.verdict, actual=actual_checks(r.quality + r.failures + verify),
                      ms=ms)
            run.outcomes = classify(run.expected_failed, run.actual, run.expected_warned)
            if "checks" in r.debug:
                run.debug_b64 = jpeg_b64(r.debug["checks"])
            photo["runs"].append(run)
            runs.append(run)
        photos.append(photo)
        print(f"{row['photo']:32} " + "  ".join(
            f"{x.group}: {x.actual_verdict}{'' if not x.mismatch else ' (MISMATCH)'}" for x in photo["runs"]))
    return photos, runs


# ------------------------------------------------------------------ summary


def per_check_counts(runs: list[Run]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for r in runs:
        for cid, outcome in r.outcomes.items():
            counts.setdefault(cid, {k: 0 for k in OUTCOMES})[outcome] += 1
    return counts


def summary(runs: list[Run], photos: list[dict]) -> dict:
    ff = sum(o == "false_fail" for r in runs for o in r.outcomes.values())
    mf = sum(o == "missed_fail" for r in runs for o in r.outcomes.values())
    mw = sum(o == "missed_warn" for r in runs for o in r.outcomes.values())
    n_photos = max(len(photos), 1)
    analyse_ms = sum(p["analyse_ms"] for p in photos) / n_photos
    docs_ms = sum(r.ms for r in runs) / n_photos
    edges = [p["edge"] for p in photos if p.get("edge")]
    return {
        "edge_halo_px": sum(e["halo_px"] + e["probe_halo_px"] for e in edges),
        "edge_hole_px": sum(e["hole_px"] for e in edges),
        "edge_grey_px": sum(e["grey_px"] for e in edges),
        "runs": len(runs),
        "good_rejected": sum(r.good_rejected for r in runs),
        "good_total": sum(r.expected_verdict == "pass" for r in runs),
        "bad_accepted": sum(r.expected_verdict == "fail" and simple_verdict(r.actual_verdict) == "pass" for r in runs),
        "verdict_ok": sum(r.verdict_ok for r in runs),
        "false_fails": ff,
        "missed_fails": mf,
        "missed_warns": mw,
        "cost": FALSE_FAIL_WEIGHT * ff + mf,
        "analyse_ms": analyse_ms,
        "docs_ms": docs_ms,
        "total_ms": analyse_ms + docs_ms,
    }


# ------------------------------------------------------------------ HTML

CSS = """
body{font-family:system-ui,Segoe UI,sans-serif;margin:24px;color:#222;background:#fafafa}
h1{margin:0 0 4px} h2{margin-top:36px} .sub{color:#666;margin-bottom:20px}
.tiles{display:flex;gap:14px;flex-wrap:wrap}
.tile{background:#fff;border:1px solid #ddd;border-radius:10px;padding:14px 18px;min-width:170px}
.tile b{display:block;font-size:30px} .tile span{color:#555;font-size:13px}
.tile.ff{border:3px solid #c62828;background:#ffebee;min-width:300px} .tile.ff b{font-size:46px;color:#c62828}
.tile.good b{color:#2e7d32}
table{border-collapse:collapse;background:#fff;font-size:13px;margin-top:8px}
th,td{border:1px solid #ddd;padding:5px 8px;text-align:left;vertical-align:top}
th{background:#f0f0f0}
tr.mismatch td{background:#fff8e1} tr.rejected td{background:#ffcdd2}
td.ffcol,th.ffcol{background:#ffebee;color:#b71c1c;font-weight:bold}
td.zero{color:#aaa;font-weight:normal}
.pass{color:#2e7d32;font-weight:bold} .warn{color:#e65100;font-weight:bold} .fail{color:#c62828;font-weight:bold}
img.thumb{height:110px;cursor:zoom-in;border:1px solid #ccc}
code{font-size:12px;white-space:pre-wrap;word-break:break-word}
#zoom{display:none;position:fixed;inset:0;background:rgba(0,0,0,.85);z-index:9;cursor:zoom-out;
      align-items:center;justify-content:center}
#zoom img{max-width:96vw;max-height:96vh}
"""

JS = """
function zoom(img){const z=document.getElementById('zoom');z.querySelector('img').src=img.src;z.style.display='flex'}
"""

OUTCOMES = ("true_pass", "true_fail", "false_fail", "missed_fail", "true_warn", "missed_warn")
WRONG = ("false_fail", "missed_fail", "missed_warn")     # outcomes that count as a mismatch
OUTCOME_TEXT = {"false_fail": "FALSE FAIL (good photo rejected)", "missed_fail": "missed fail",
                "missed_warn": "missed warning"}


def _e(x) -> str:
    return html.escape(str(x))


def _fmt(v) -> str:
    from engine.debug import _short

    return _short(v)


def _img(b64: str, alt: str) -> str:
    if not b64:
        return "<span class='zero'>none</span>"
    return f"<img class='thumb' alt='{_e(alt)}' src='data:image/jpeg;base64,{b64}' onclick='zoom(this)'>"


def _lvl(level: str) -> str:
    return f"<span class='{level}'>{level.upper()}</span>"


def render(photos: list[dict], runs: list[Run], s: dict, docs: dict) -> str:
    out = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Photo One accuracy report</title>"
           f"<style>{CSS}</style><script>{JS}</script></head><body>"
           "<div id='zoom' onclick=\"this.style.display='none'\"><img alt=''></div>",
           "<h1>Accuracy report</h1>",
           f"<div class='sub'>{len(photos)} photos x 2 documents: edits = <b>{_e(docs['edits'].slug)}</b>, "
           f"no edits = <b>{_e(docs['no_edits'].slug)}</b> &middot; generated {time.strftime('%Y-%m-%d %H:%M')}"
           " &middot; this report changes no thresholds</div>"]

    # ---- tiles: false fails first and biggest
    out.append("<div class='tiles'>")
    out.append(f"<div class='tile ff'><b>{s['good_rejected']}</b><span>good photos REJECTED "
               f"(of {s['good_total']} that should pass)<br>{s['false_fails']} false-fail checks in total</span></div>")
    out.append(f"<div class='tile'><b>{s['missed_fails']}</b><span>missed fails (checks that should have failed)"
               f"<br>{s['bad_accepted']} bad photos accepted &middot; {s['missed_warns']} missed warnings</span></div>")
    acc_cls = "good" if s["verdict_ok"] == s["runs"] else ""
    out.append(f"<div class='tile {acc_cls}'><b>{s['verdict_ok']}/{s['runs']}</b><span>verdicts correct</span></div>")
    out.append(f"<div class='tile'><b>{s['cost']}</b><span>customer cost = {FALSE_FAIL_WEIGHT} x false fails"
               " + missed fails<br>(lower is better)</span></div>")
    out.append(f"<div class='tile'><b>{s['total_ms'] / 1000:.1f} s</b><span>average per photo<br>"
               f"analyse {s['analyse_ms'] / 1000:.1f} s + both documents {s['docs_ms'] / 1000:.1f} s</span></div>")
    out.append(f"<div class='tile'><b>{s['edge_halo_px']} / {s['edge_hole_px']} / {s['edge_grey_px']}</b>"
               "<span>edge quality, all photos: halo px (target + dark probe) / hole px (hair top) / "
               "old-wall px<br>(lower is better; a metric, not a check)</span></div>")
    out.append("</div>")

    # ---- overall table
    out.append("<h2>Every photo</h2><p>Red row = a good photo rejected. Yellow row = any other mismatch "
               "(wrong verdict, or the right verdict for the wrong reasons). Click an image to enlarge it.</p>")
    out.append("<table><tr><th>photo</th><th>doc</th><th>expected</th><th>actual</th><th>failed</th>"
               "<th>warned</th><th>wrong checks</th><th>debug image</th><th>time</th><th>edge quality</th></tr>")
    for p in photos:
        for i, r in enumerate(p["runs"]):
            cls = "rejected" if r.good_rejected else "mismatch" if r.mismatch else ""
            wrong = [f"<span class='fail'>{_e(c)}</span> (false fail)" if o == "false_fail"
                     else f"{_e(c)} (missed warning)" if o == "missed_warn" else f"{_e(c)} (missed)"
                     for c, o in r.outcomes.items() if o in WRONG]
            exp = _lvl(r.expected_verdict) + (f"<br>{_e(' '.join(sorted(r.expected_failed)))}" if r.expected_failed else "")
            if r.expected_warned:
                exp += f"<br><small>warn: {_e(' '.join(sorted(r.expected_warned)))}</small>"
            first = (f"<td rowspan='{len(p['runs'])}'>{_img(p['thumb'], p['name'])}<br><b>{_e(p['name'])}</b>"
                     f"<br><small>{_e(p['note'])}</small><br><small>analyse {p['analyse_ms'] / 1000:.1f} s</small></td>"
                     if i == 0 else "")
            edge = p.get("edge")
            edge_td = ((f"<td rowspan='{len(p['runs'])}'><small>" + (
                f"halo {edge['halo_px']} (probe {edge['probe_halo_px']})<br>holes {edge['hole_px']}<br>"
                f"old wall {edge['grey_px']}<br>fine hair {edge['strand_px']}" if edge else "no cut-out")
                + "</small></td>") if i == 0 else "")
            out.append(f"<tr class='{cls}'>{first}<td>{_e(r.group)}<br><small>{_e(r.doc)}</small></td>"
                       f"<td>{exp}</td><td>{_lvl(r.actual_verdict)}</td><td>{_e(' '.join(r.failed_ids)) or '-'}</td>"
                       f"<td>{_e(' '.join(r.warned_ids)) or '-'}</td><td>{'<br>'.join(wrong) or '-'}</td>"
                       f"<td>{_img(r.debug_b64, r.photo + ' ' + r.doc)}</td><td>{r.ms / 1000:.1f} s</td>{edge_td}</tr>")
    out.append("</table>")

    # ---- per check
    counts = per_check_counts(runs)
    order = sorted(counts, key=lambda c: (-counts[c]["false_fail"], -counts[c]["missed_fail"],
                                          -counts[c]["missed_warn"], c))
    out.append("<h2>Per check</h2><p>Counted over every photo x document where the check ran or was expected "
               "to fail. <b>False fail</b> = the check rejected a photo it should have passed.</p>")
    out.append("<table><tr><th>check</th><th class='ffcol'>false fails</th><th>missed fails</th>"
               "<th>true fails</th><th>true passes</th><th>true warns</th><th>missed warns</th></tr>")
    for c in order:
        n = counts[c]
        ff_cls = "ffcol" if n["false_fail"] else "ffcol zero"
        out.append(f"<tr><td>{_e(c)}</td><td class='{ff_cls}'>{n['false_fail']}</td><td>{n['missed_fail']}</td>"
                   f"<td>{n['true_fail']}</td><td>{n['true_pass']}</td><td>{n['true_warn']}</td>"
                   f"<td>{n['missed_warn']}</td></tr>")
    out.append("</table>")

    # ---- mismatch details
    details = [(r, c, o) for r in runs for c, o in r.outcomes.items() if o in WRONG]
    details.sort(key=lambda x: (x[2] != "false_fail", x[1], x[0].photo))
    out.append("<h2>Mismatches: measured value vs threshold</h2>"
               "<p>Use these to decide whether a threshold in <code>engine/config.py</code> needs tuning, "
               "or whether the label is wrong.</p>")
    if not details:
        out.append("<p class='pass'>No mismatches.</p>")
    else:
        out.append("<table><tr><th>what</th><th>check</th><th>photo</th><th>doc</th><th>actual level</th>"
                   "<th>measured value</th><th>threshold</th><th>message to customer</th></tr>")
        for r, cid, o in details:
            c = r.actual.get(cid)
            what = f"<span class='fail'>{OUTCOME_TEXT[o]}</span>" if o == "false_fail" else OUTCOME_TEXT[o]
            if c is None:
                cells = "<td>not run</td><td>-</td><td>-</td><td>-</td>"
            else:
                cells = (f"<td>{_lvl(c.level)}</td><td><code>{_e(_fmt(c.value))}</code></td>"
                         f"<td><code>{_e(_fmt(c.threshold))}</code></td><td>{_e(c.message) or '-'}</td>")
            out.append(f"<tr><td>{what}</td><td>{_e(cid)}</td><td>{_e(r.photo)}</td><td>{_e(r.doc)}</td>{cells}</tr>")
        out.append("</table>")
    out.append("</body></html>")
    return "\n".join(out)


# ------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--edits-doc", default="eu-schengen-visa", help="a document with edits_allowed true")
    parser.add_argument("--no-edits-doc", default="us-passport", help="a document with edits_allowed false")
    parser.add_argument("--out", type=Path, default=EVAL / "report.html")
    args = parser.parse_args(argv)

    from engine.pipeline import get_document

    docs = {"edits": get_document(args.edits_doc), "no_edits": get_document(args.no_edits_doc)}
    for group, want in (("edits", True), ("no_edits", False)):
        if docs[group].edits_allowed != want:
            print(f"error: {docs[group].slug} has edits_allowed={docs[group].edits_allowed}, not right for '{group}'",
                  file=sys.stderr)
            return 2
    rows = [row for path, folder in LABEL_SOURCES for row in read_labels(path, folder)]
    if not rows:
        print("error: no labels found (eval/labels.csv)", file=sys.stderr)
        return 1
    if not (EVAL / "variants" / "labels.csv").exists():
        print("note: no variants yet; run scripts/make_variants.py to add them", file=sys.stderr)

    photos, runs = run_all(rows, docs)
    s = summary(runs, photos)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(photos, runs, s, docs), encoding="utf-8")
    print(f"\ngood photos rejected: {s['good_rejected']}/{s['good_total']}   false fails: {s['false_fails']}   "
          f"missed fails: {s['missed_fails']}   missed warns: {s['missed_warns']}   verdicts correct: {s['verdict_ok']}/{s['runs']}   "
          f"avg {s['total_ms'] / 1000:.1f} s/photo   edge halo/hole/old-wall px: "
          f"{s['edge_halo_px']}/{s['edge_hole_px']}/{s['edge_grey_px']}")
    print(f"saved {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
