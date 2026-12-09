r"""Before/after gallery of background-replacement edges -> eval\quality.html.

From backend\ (PowerShell), after edge_debug runs have filled eval\edge_debug\<tag>\:
    python scripts\edge_debug.py --tag after                                  (new code, isnet)
    python scripts\edge_debug.py --tag after --models birefnet-portrait-int8  (new code, final model)
    (before: edge_debug.py run with --tag before in a worktree of the commit before the fixes)
    python scripts\quality_gallery.py
    start eval\quality.html

One row per example photo; one column per run (before / isnet, after / isnet, after / 8-bit
BiRefNet). Each column: the head on the target colour, and zoomed crops of the hair top and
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
OUT = BACKEND / "eval" / "edge_debug"
RUNS = [("before", "isnet-general-use", "Before (old edges, isnet)"),
        ("after", "isnet-general-use", "After: preview model (isnet)"),
        ("after", "birefnet-portrait-int8", "After: final model (8-bit BiRefNet)")]
ZOOM_W = 220          # px, width of each zoomed crop (nearest-neighbour, so pixels stay visible)
HEAD_H = 300          # px, height of the head thumbnail
SCORES = [("halo_px", "halo on target"), ("probe_halo_px", "halo on dark probe"),
          ("hole_px", "holes (hair top)"), ("grey_px", "old-wall pixels"), ("strand_px", "fine-hair px kept"),
          ("model_s", "model s")]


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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=BACKEND / "eval" / "quality.html")
    args = ap.parse_args(argv)
    scores = {tag: json.loads((OUT / tag / "scores.json").read_text()) if (OUT / tag / "scores.json").exists() else {}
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
           "<table><tr><th>photo</th>" + "".join(f"<th>{html.escape(r[2])}</th>" for r in RUNS) + "</tr>"]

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
        out.append("</tr>")
    out.append("</table></body></html>")
    args.out.write_text("\n".join(out), encoding="utf-8")
    print(f"saved {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
