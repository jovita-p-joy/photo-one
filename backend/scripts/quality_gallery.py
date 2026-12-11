r"""Before/after gallery of background-replacement edges -> eval\quality.html.

From backend\ (PowerShell), after edge_debug runs have filled eval\edge_debug\<tag>\:
    python scripts\edge_debug.py --tag after                                  (new code, isnet)
    python scripts\edge_debug.py --tag after --models birefnet-portrait-int8  (new code, final model)
    (before: edge_debug.py run with --tag before in a worktree of the commit before the fixes)
    python scripts\finish_debug.py                                            (studio finish columns)
    python scripts\quality_gallery.py
    start eval\quality.html

One row per example photo; one column per run (before / isnet, after / isnet, after / 8-bit
BiRefNet), then two STUDIO FINISH columns (before / after, from scripts\finish_debug.py: the
real digital output of in-passport (white) and the EU visa (light grey), final model). Each column: the head on the target colour, and zoomed crops of the hair top and
both shoulders on the target colour AND on a dark probe colour (a light glow is invisible on
white, so the probe shows it), plus the edge-quality numbers. All columns use the SAME zoom
boxes (from the first available run), so the crops line up.
"""
from __future__ import annotations

import argparse
import base64
import html
import io
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
OUT = BACKEND / "eval" / "edge_debug"
RUNS = [("before", "isnet-general-use", "Before (old edges, isnet)"),
        ("after", "isnet-general-use", "After: preview model (isnet)"),
        ("after", "birefnet-portrait-int8", "After: final model (8-bit BiRefNet)")]
ZOOM_W = 220          # px, width of each zoomed crop (nearest-neighbour, so pixels stay visible)
HEAD_H = 300          # px, height of the head thumbnail
FINISH = OUT / "finish"
FINISH_MODEL = "birefnet-portrait-int8"     # the finish columns show the final (paid) files
FINISH_DOCS = [("in-passport", "white, in-passport"), ("eu-schengen-visa", "light grey, EU visa")]
FINISH_NUMBERS = [("wb_used", "white balance used"), ("wb_gains", "WB gains (R, G, B)"),
                  ("exposure_gain", "exposure gain"), ("skin_guard_scale", "skin guard (1 = full)"),
                  ("skin_dL", "face change L*"), ("skin_dab", "face change a*b*"),
                  ("photo_edge_sigma", "photo blur across outline, px"),
                  ("alpha_edge_sigma", "mask blur on outline, px"),
                  ("edge_soften_sigma", "edge softened by, px"),
                  ("photo_grain", "photo grain (0-1)"), ("grain_added", "grain added to edge (0-1)")]
STUDIO = OUT / "studio"
PREVIEWS = OUT / "previews"   # scripts/preview_debug.py: the watermarked previews the browser gets
STUDIO_H = 420        # px, height of each studio portrait
STUDIO_FACE_W = 320   # px, width of the face zoom
CHANGE_GAIN = 8       # the change map shows |after - before| x this (grain and edge are subtle)
SCORES = [("halo_px", "halo on target"), ("probe_halo_px", "halo on dark probe"),
          ("hole_px", "holes (hair top)"), ("grey_px", "old-wall pixels"), ("strand_px", "fine-hair px kept"),
          ("model_s", "model s")]


def _studio_zooms(img: Image.Image, g: dict) -> list[tuple[str, Image.Image]]:
    """Face zoom (under the eyes) and hair-side zoom (outline, glints), from the file's guides."""
    hh = g["chin_y"] - g["top_y"]
    face = img.crop(tuple(round(c) for c in (g["eye_x"] - 0.42 * hh, g["top_y"] + 0.18 * hh,
                                             g["eye_x"] + 0.42 * hh, g["chin_y"] + 0.02 * hh)))
    side = img.crop(tuple(round(c) for c in (max(0, g["eye_x"] - 0.95 * hh), g["top_y"] + 0.15 * hh,
                                             g["eye_x"] - 0.2 * hh, min(img.height, g["chin_y"] + 0.45 * hh))))
    out = []
    for name, im in (("face", face), ("hair side", side)):
        if im.width > 2 and im.height > 2:
            out.append((name, im.resize((STUDIO_FACE_W, round(im.height * STUDIO_FACE_W / im.width)), Image.LANCZOS)))
    return out


def previews_section() -> str:
    """The customer's watermarked preview (what the browser gets before payment): the one a
    phone test was SERVED (copied from storage as <photo>__served.jpg), and the worker's
    compute() now with DEMO_STUDIO off and on (scripts/preview_debug.py)."""
    path = PREVIEWS / "previews.json"
    if not path.exists():
        return "<p class='miss'>Customer previews: not run (python scripts/preview_debug.py).</p>"
    data = json.loads(path.read_text(encoding="utf-8"))
    cols = [("served", "Served to the phone (before)"), ("normal", "Now: DEMO_STUDIO off"),
            ("studio", "Now: DEMO_STUDIO on")]
    rows = []
    for photo, modes in data.items():
        cells = [f"<td><b>{html.escape(photo)}</b></td>"]
        for key, _ in cols:
            f = PREVIEWS / f"{photo}__{key}.jpg"
            if not f.exists():
                cells.append("<td class='miss'>not available</td>")
                continue
            img = Image.open(f).convert("RGB")
            full = img.resize((round(img.width * STUDIO_H / img.height), STUDIO_H), Image.LANCZOS)
            v = modes.get(key) or {}
            g = v.get("guides") or {}
            nums = []
            if v:
                nums = [("verdict", v["verdict"]), ("output", v.get("output")),
                        ("rule head %", v.get("rule_head_pct")),
                        ("space above hair, % of height", round(100 * g["top"], 1) if "top" in g else "?"),
                        ("head, % of height", round(100 * (g["chin"] - g["top"]), 1) if g else "?"),
                        ("studio notice", "yes" if v.get("studio_notice") else "no")]
            table = "".join(f"<tr><td>{k}</td><td>{html.escape(str(val))}</td></tr>" for k, val in nums)
            cells.append(f"<td><img src='{b64(full, 'JPEG')}' height='{STUDIO_H}' onclick='zoom(this)' alt='{key}'>"
                         f"<table class='s'>{table}</table></td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    head = "".join(f"<th>{html.escape(c[1])}</th>" for c in cols)
    return ("<h2>Customer previews (watermarked, before payment)</h2>"
            "<p>What the browser shows before payment, made by the worker's own <code>compute()</code>. "
            "<b>Served</b>: the preview the evening phone test got. It was made by a worker that had been "
            "running since before the latest code and without studio mode, with the in-passport rule as the "
            "database has it (80-85 % head, admin-edited, so the rule file's change did not reach it). "
            "<b>Now</b>: the same photo and rule; normal mode keeps at least 8 % of the height above the hair; "
            "studio mode gives the preview the studio framing and the studio finish, watermark on top.</p>"
            f"<table><tr><th>photo</th>{head}</tr>{''.join(rows)}</table>")


def studio_section() -> str:
    """Demo studio mode, medium: the normal in-passport file, medium BEFORE this round of
    fixes (eval/edge_debug/studio/before/) and medium now, each with face and hair zooms
    (from scripts/studio_debug.py)."""
    path = STUDIO / "studio.json"
    if not path.exists():
        return "<p class='miss'>Demo studio mode: not run (python scripts/studio_debug.py).</p>"
    from engine import config      # the current default strength
    data = json.loads(path.read_text(encoding="utf-8"))
    before = json.loads((STUDIO / "before" / "studio.json").read_text(encoding="utf-8")) \
        if (STUDIO / "before" / "studio.json").exists() else {}
    strength = config.STUDIO_RETOUCH
    cols = [("Normal in-passport file", STUDIO, "normal", data),
            (f"Studio {strength}: before", STUDIO / "before", strength, before),
            (f"Studio {strength}: after (now)", STUDIO, strength, data)]
    head = "".join(f"<th>{html.escape(c[0])}</th>" for c in cols)
    rows = []
    for photo in data:
        cells = [f"<td><b>{html.escape(photo)}</b></td>"]
        for _, folder, name, src in cols:
            v = src.get(photo, {}).get(name)
            f = folder / f"{photo}__{name}.png"
            if v is None or not f.exists():
                cells.append("<td class='miss'>not made then</td>")
                continue
            img = Image.open(f).convert("RGB")
            full = img.resize((round(img.width * STUDIO_H / img.height), STUDIO_H), Image.LANCZOS)
            zooms = "".join(f"<div>{n}<img src='{b64(z, 'JPEG')}' onclick='zoom(this)' alt='{n}'></div>"
                            for n, z in _studio_zooms(img, v["guides"]))
            r = v.get("retouch") or {}
            nums = [("verdict", v["verdict"]), ("head % of height", v["head_pct"])]
            if v.get("mask_model", "birefnet-portrait-int8") != "birefnet-portrait-int8":
                nums.append(("mask", f"{v['mask_model']} (BiRefNet ran out of memory)"))
            if r:
                if "cast_db" in r:
                    nums += [("face L* in / brightening (1 = full)", f"{r['skin_L_in']} / {r['bright_lift_scale']}"),
                             ("cool cast fixed, b* added to skin", r["cast_db"]),
                             ("blue taken out of the hair (share)", r.get("hair_blue_removed")),
                             ("black point moved, L*", r["black_dL"])]
                nums.append(("under-eye lift, peak L*", r.get("under_eye_lift_L")))
                hair = r.get("hair") or {}
                if hair:
                    nums += [("hair: gaps filled / frizz removed px", f"{hair['filled_px']} / {hair['removed_px']}"),
                             ("old wall in hair removed px", hair["glint_px"])]
            table = "".join(f"<tr><td>{k}</td><td>{html.escape(str(val))}</td></tr>" for k, val in nums)
            cells.append(f"<td><img src='{b64(full, 'JPEG')}' height='{STUDIO_H}' onclick='zoom(this)' alt='{name}'>"
                         f"<div class='z'>{zooms}</div><table class='s'>{table}</table></td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return (f"<h2>Demo studio mode ({html.escape(strength)}): before / after</h2>"
            "<p>Studio portrait framing and retouch on pure white: a DEMO look, not for official documents. "
            "<b>Before</b>: the previous round (neat hair, soft edge). <b>After</b>, for indoor evening light: "
            "a face that is already bright is not brightened further; a black point (the darkest 1 % of the "
            "person towards L* 10, the face spared) and contrast around the face's own brightness, so it is not "
            "flat; a cool / blue cast on the skin turned back to a warm hue, and that share of the blue taken "
            "out of the hair (a blue scarf stays blue); eye whites clean, never blue; 8 % of the height above "
            "the hair (was 6 %). Well-lit photos get none of the light fixes (0 in the numbers). "
            "Click any image to enlarge.</p>"
            f"<table><tr><th>photo</th>{head}</tr>{''.join(rows)}</table>")


def b64(img: Image.Image, fmt: str = "PNG") -> str:
    buf = io.BytesIO()
    img.save(buf, fmt, **({"quality": 85} if fmt == "JPEG" else {}))
    return f"data:image/{fmt.lower()};base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def zoom(img: Image.Image, box: list[int]) -> Image.Image:
    c = img.crop(tuple(box))
    return c.resize((ZOOM_W, max(1, round(c.height * ZOOM_W / max(c.width, 1)))), Image.NEAREST)


def head_box(alpha: np.ndarray) -> tuple[int, int, int, int]:
    """Bounding box of the person (alpha > 0.5), padded 5 %."""
    ys, xs = np.nonzero(alpha > 0.5)
    if ys.size == 0:
        return 0, 0, alpha.shape[1], alpha.shape[0]
    pad = int(0.05 * max(alpha.shape))
    return (max(0, xs.min() - pad), max(0, ys.min() - pad),
            min(alpha.shape[1], xs.max() + pad), min(alpha.shape[0], ys.max() + pad))


def finish_boxes(g: dict, img: Image.Image) -> dict[str, list[int]]:
    """Zoom boxes on a finished output, from its verify guides (output px): face (tone,
    colour noise), hair top (light wrap, edge softness), left shoulder (sharpening guard)."""
    d = max(g["chin_y"] - g["eye_y"], 10.0)
    x, w, h = g["eye_x"], img.width, img.height

    def clamp(x0, y0, x1, y1):
        return [int(max(0, x0)), int(max(0, y0)), int(min(w, x1)), int(min(h, y1))]

    boxes = {"face": clamp(x - 0.9 * d, g["eye_y"] - 0.35 * d, x + 0.9 * d, g["chin_y"] + 0.1 * d)}
    if "top_y" in g:
        boxes["hair_top"] = clamp(x - 0.8 * d, g["top_y"] - 0.25 * d, x + 0.8 * d, g["top_y"] + 0.45 * d)
    # Shoulder: first non-background pixel from the left, one eye-to-chin below the chin.
    y = int(min(h - 5, g["chin_y"] + d))
    row = np.asarray(img.convert("RGB"))[y].astype(int)
    person = np.flatnonzero(np.abs(row - row[0]).sum(axis=1) > 12)
    if person.size:
        sx = person[0]
        boxes["shoulder"] = clamp(sx - 0.4 * d, y - 0.4 * d, sx + 0.4 * d, y + 0.4 * d)
    return boxes


def finish_cell(photo: str, label: str, data: dict) -> str:
    """One finish column cell: each document's output, its zooms and (after) the numbers."""
    entry = data.get(photo, {}).get(FINISH_MODEL, {})
    parts = []
    for slug, name in FINISH_DOCS:
        e = entry.get(slug)
        before, path = FINISH / f"{photo}__{FINISH_MODEL}__{slug}__before.png", \
            FINISH / f"{photo}__{FINISH_MODEL}__{slug}__{label}.png"
        if not e or not path.exists() or not before.exists():
            parts.append(f"<div class='miss'>{html.escape(name)}: not run</div>")
            continue
        img = Image.open(path).convert("RGB")
        boxes = finish_boxes(e["guides"], Image.open(before))   # same boxes before and after
        if label == "after" and "hair_top" in boxes:
            # Where the finish changed pixels at the hair edge, amplified: grain and edge
            # softening are a few levels each, invisible side by side at this size.
            a = np.asarray(img, np.int16)
            b = np.asarray(Image.open(before).convert("RGB"), np.int16)
            diff = np.clip(np.abs(a - b).max(axis=2) * CHANGE_GAIN, 0, 255).astype(np.uint8)
            boxes = {**boxes, "change_x8": boxes["hair_top"]}
            change = Image.fromarray(diff).convert("RGB")
        else:
            change = None
        thumb = img.resize((max(1, round(img.width * HEAD_H / img.height)), HEAD_H), Image.LANCZOS)
        parts.append(f"<div><b>{html.escape(name)}</b> &middot; verdict {e.get('verdict_' + label)}"
                     f"<img src='{b64(thumb, 'JPEG')}' height='{HEAD_H}' onclick='zoom(this)' alt='output'>"
                     "<div class='z'>" + "".join(
                         f"<div>{k.replace('_', ' ')}<img src='{b64(zoom(change if k == 'change_x8' else img, b))}' "
                         f"onclick='zoom(this)' alt='{k}'></div>"
                         for k, b in boxes.items()) + "</div>")
        if label == "after" and e.get("finish"):
            f = e["finish"]
            parts.append("<table class='s'>" + "".join(
                f"<tr><td>{lab}</td><td>{html.escape(str(f.get(k)))}</td></tr>" for k, lab in FINISH_NUMBERS) + "</table>")
        parts.append("</div>")
    return f"<td>{''.join(parts)}</td>"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=BACKEND / "eval" / "quality.html")
    args = ap.parse_args(argv)
    scores = {tag: json.loads((OUT / tag / "scores.json").read_text(encoding="utf-8")) if (OUT / tag / "scores.json").exists() else {}
              for tag in {r[0] for r in RUNS}}
    photos = sorted({p for tag in scores.values() for p in tag})
    if not photos:
        print("no edge_debug results: run scripts\\edge_debug.py first", file=sys.stderr)
        return 1

    css = ("body{font-family:system-ui,Segoe UI,sans-serif;margin:24px;background:#fafafa;color:#222}"
           "table{border-collapse:collapse;background:#fff} td,th{border:1px solid #ddd;padding:8px;vertical-align:top}"
           "th{background:#f0f0f0;text-align:left} img{display:block;margin:2px 0;cursor:zoom-in}"
           ".z{display:flex;gap:4px;flex-wrap:wrap} .z div{font-size:11px;color:#555}"
           ".s td{border:none;padding:1px 6px;font-size:12px} .good{color:#2e7d32;font-weight:bold}"
           ".bad{color:#c62828;font-weight:bold} .miss{color:#999}"
           "#zoom{display:none;position:fixed;inset:0;background:rgba(0,0,0,.85);align-items:center;justify-content:center;cursor:zoom-out}"
           "#zoom img{max-width:96vw;max-height:96vh;image-rendering:pixelated}")
    js = "function zoom(i){const z=document.getElementById('zoom');z.querySelector('img').src=i.src;z.style.display='flex'}"
    out = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Edge quality: before / after</title>"
           f"<style>{css}</style><script>{js}</script></head><body>"
           "<div id='zoom' onclick=\"this.style.display='none'\"><img alt=''></div>",
           "<h1>Background edges: before / after</h1>",
           f"<p>Generated {time.strftime('%Y-%m-%d %H:%M')}. Zoomed crops are enlarged pixel for pixel. "
           "<b>Halo</b> = edge pixel lighter than both the person nearby and the background (a glow); "
           "the dark <b>probe</b> background shows a light glow that white hides. <b>Holes</b> = see-through "
           "pixels inside the hair outline above the eyes. <b>Old-wall pixels</b> = the old background's colour "
           "shown as hair. Fewer is better for all three; <b>fine-hair px</b> = soft strands kept outside the "
           "outline (more = finer hair edge). Click any image to enlarge.</p>"
           "<p><b>Read the pictures, not only the numbers.</b> The scores look at the edge band only: they do "
           "not see a missing arm, a notch cut into the shoulder or a flap of wall kept beside the hair (isnet "
           "does all three on these photos; 8-bit BiRefNet does none). BiRefNet's higher hole count on some "
           "photos is mostly see-through between real hair strands at the rim.</p>",
           "<p><b>Studio finish</b> (last two columns; documents that allow edits only: AE, EU, IN): gentle "
           "white balance from the old wall (only a light, nearly grey wall), an exposure lift (never darker), "
           "a skin-tone guard on the face, colour-noise reduction, matched grain and edge softness, a light "
           "wrap of the new background on the outer edge and light sharpening after the resize. No reshaping. "
           "The background stays exactly the rule's colour. Same zoom boxes before and after. "
           "<b>change x8</b> = where the finish changed the hair edge (|after - before| x 8, white = more): "
           "grain and edge softening show as a speckled band along the outline.</p>",
           previews_section(),
           studio_section(),
           "<h2>Background edges and studio finish</h2>",
           "<table><tr><th>photo</th>" + "".join(f"<th>{html.escape(r[2])}</th>" for r in RUNS)
           + "<th>Studio finish: before (final model)</th><th>Studio finish: after</th></tr>"]
    fdata = json.loads((FINISH / "finish.json").read_text(encoding="utf-8")) if (FINISH / "finish.json").exists() else {}

    for photo in photos:
        # Same zoom boxes for every column: from the first run that has this photo.
        first = next(((t, m) for t, m, _ in RUNS if m in scores.get(t, {}).get(photo, {})), None)
        boxes = scores[first[0]][photo][first[1]].get("regions", {}) if first else {}
        base = scores.get("before", {}).get(photo, {}).get("isnet-general-use", {})
        out.append(f"<tr><td><b>{html.escape(photo)}</b></td>")
        for tag, model, _ in RUNS:
            r = scores.get(tag, {}).get(photo, {}).get(model)
            stem = OUT / tag / f"{photo}__{model}"
            if r is None or not Path(f"{stem}__target.png").exists():
                out.append("<td class='miss'>not run</td>")
                continue
            target = Image.open(f"{stem}__target.png").convert("RGB")
            probe = Image.open(f"{stem}__probe.png").convert("RGB")
            alpha = np.load(f"{stem}__alpha.npy").astype(np.float32)
            hb = head_box(alpha)
            head = target.crop(hb)
            head = head.resize((max(1, round(head.width * HEAD_H / head.height)), HEAD_H), Image.LANCZOS)
            cell = [f"<img src='{b64(head, 'JPEG')}' height='{HEAD_H}' onclick='zoom(this)' alt='result'>"]
            for name, box in boxes.items():
                cell.append(f"<div class='z'><div>{name.replace('_', ' ')}<img src='{b64(zoom(target, box))}' "
                            f"onclick='zoom(this)' alt='{name}'></div><div>on probe<img src='{b64(zoom(probe, box))}' "
                            f"onclick='zoom(this)' alt='{name} probe'></div></div>")
            rows = []
            for key, label in SCORES:
                v = r.get(key)
                cls = ""
                if tag != "before" and key in ("halo_px", "probe_halo_px", "hole_px", "grey_px") and key in base:
                    cls = "good" if v < base[key] else "bad" if v > base[key] else ""
                rows.append(f"<tr><td>{label}</td><td class='{cls}'>{v}</td></tr>")
            cell.append(f"<table class='s'>{''.join(rows)}</table>")
            out.append(f"<td>{''.join(cell)}</td>")
        out.append(finish_cell(photo, "before", fdata) + finish_cell(photo, "after", fdata))
        out.append("</tr>")
    out.append("</table></body></html>")
    args.out.write_text("\n".join(out), encoding="utf-8")
    print(f"saved {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
