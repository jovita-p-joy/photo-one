r"""Studio portrait lab: original / natural / bright / warm side by side -> eval\studio_lab\.

From backend\ (PowerShell):
    python scripts\studio_lab.py                       eval photos perfect, classroom, dark_blue
                                                       + the latest phone and laptop uploads
    python scripts\studio_lab.py path\to\photo.jpg     these photos only
    python scripts\studio_lab.py --model isnet-general-use   (the preview model; default: the
                                                       final model, FINAL_BG_MODEL)
Then open eval\studio_lab\index.html.

Runs the same steps as the studio pipeline (engine/portrait.py), once per photo up to the
colour look, then each look. Prints the time of every step. Output images contain real faces:
eval\ is gitignored.
"""
from __future__ import annotations

import argparse
import html
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from engine import config  # noqa: E402
from engine.crop import compute_crop  # noqa: E402
from engine.image_io import load_image  # noqa: E402
from engine.pipeline import analyse, documents_from_disk  # noqa: E402
from engine.portrait import LOOKS, finish_portrait, prepare_portrait  # noqa: E402
from engine.studio import studio_document  # noqa: E402

OUT = BACKEND / "eval" / "studio_lab"
EVAL_PHOTOS = ["perfect.jpg", "classroom.jpg", "dark_blue.jpg"]
E2E_SIZE = (720, 960)          # the e2e fake-camera photo: an eval photo again, skipped


def latest_uploads() -> list[tuple[str, bytes]]:
    """The newest original upload shaped like a phone photo (portrait) and the newest shaped
    like a laptop webcam frame (landscape), from the dev database + storage."""
    try:
        from sqlalchemy import select

        from app.database import SessionLocal
        from app.models import Photo
        from app.storage import get_storage
    except Exception as e:  # noqa: BLE001 - the lab still runs on the eval photos
        print(f"(no uploads: {e})")
        return []
    found: dict[str, tuple[str, bytes]] = {}
    try:
        with SessionLocal() as s:
            rows = s.scalars(select(Photo).where(Photo.kind == "original", Photo.deleted_at.is_(None))
                             .order_by(Photo.created_at.desc()).limit(200)).all()
            for p in rows:
                if not p.width_px or not p.height_px or (p.width_px, p.height_px) == E2E_SIZE:
                    continue
                shape = "phone" if p.height_px > p.width_px else "laptop"
                if shape in found:
                    continue
                try:
                    data = get_storage().open(p.storage_key)
                except Exception:  # noqa: BLE001
                    continue
                found[shape] = (f"upload_{shape}_{p.created_at:%Y%m%d_%H%M}", data)
                if len(found) == 2:
                    break
    except Exception as e:  # noqa: BLE001
        print(f"(no uploads: {e})")
    return list(found.values())


def save_jpeg(rgb: np.ndarray, path: Path, max_h: int | None = None, q: int = 92) -> None:
    img = Image.fromarray(rgb)
    if max_h and img.height > max_h:
        img = img.resize((round(img.width * max_h / img.height), max_h), Image.LANCZOS)
    img.save(path, quality=q)


def run_one(name: str, image: np.ndarray, model: str, doc) -> dict:
    timing: dict[str, float] = {}
    t = time.perf_counter()
    analysis = analyse(image, model, studio=True)
    timing["analyse_total"] = round((time.perf_counter() - t) * 1000, 1)
    timing.update({f"analyse_{k}": v for k, v in analysis.timing_ms.items()})
    row = {"name": name, "src": f"{name}_original.jpg", "looks": {}, "timing_ms": timing}
    save_jpeg(image, OUT / row["src"], max_h=1200)
    if analysis.face.face is None:
        row["error"] = analysis.face.reason or "no face"
        return row
    biggest = max(doc.outputs, key=lambda o: o.pixel_size()[1])
    plan = compute_crop(analysis.face, analysis.head, doc, biggest)
    size = biggest.pixel_size()
    p = prepare_portrait(analysis.image, analysis.bg.alpha, analysis.foreground, analysis.face.face, plan, size)
    for look in LOOKS:
        rgb = finish_portrait(p, look)
        fn = f"{name}_{look}.jpg"
        save_jpeg(rgb, OUT / fn)
        row["looks"][look] = fn
    timing.update({f"portrait_{k}": v for k, v in p.timing.items()})
    row["report"] = {**p.report, "grain": round(p.grain, 4), "head_pct": round(plan.target_pct, 1),
                     "padded": plan.pad, "source_crop": [plan.box[2] - plan.box[0], plan.box[3] - plan.box[1]]}
    return row


def page(rows: list[dict], model: str) -> str:
    looks = list(LOOKS)
    parts = [f"""<!doctype html><meta charset="utf-8"><title>Studio lab</title>
<style>body{{font:14px system-ui;margin:24px;background:#eceae6;color:#222}}
.row{{background:#fff;border-radius:12px;padding:16px;margin:0 0 24px}}
.grid{{display:grid;grid-template-columns:repeat({1 + len(looks)},1fr);gap:12px}}
figure{{margin:0}} img{{width:100%;border-radius:6px;display:block;background:#ddd}}
figcaption{{font-weight:600;margin:6px 0 0}} pre{{font-size:11px;white-space:pre-wrap;color:#555}}
</style><h1>Studio portrait lab</h1>
<p>Background model: <b>{html.escape(model)}</b>. Default look: <b>{config.STUDIO_LOOK}</b>.
Click an image for full size (1350 x 1800).</p>"""]
    for r in rows:
        figs = [f'<figure><a href="{r["src"]}"><img src="{r["src"]}"></a><figcaption>original</figcaption></figure>']
        for look in looks:
            if look in r["looks"]:
                fn = r["looks"][look]
                figs.append(f'<figure><a href="{fn}"><img src="{fn}"></a><figcaption>{look}</figcaption></figure>')
        info = r.get("error") or json.dumps({"timing_ms": r["timing_ms"], **r.get("report", {})}, indent=1)
        parts.append(f'<div class="row"><h2>{html.escape(r["name"])}</h2><div class="grid">{"".join(figs)}</div>'
                     f'<pre>{html.escape(info)}</pre></div>')
    return "\n".join(parts)


def run_child(name: str, data: bytes, args: argparse.Namespace) -> dict:
    """One photo in its own process, like the worker's jobs: every model (BiRefNet, GFPGAN,
    Real-ESRGAN) is freed after it, so a long run fits in a laptop's memory."""
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "in.jpg", Path(tmp) / "row.json"
        src.write_bytes(data)
        done = subprocess.run([sys.executable, __file__, str(src), "--model", args.model, "--doc", args.doc,
                               "--row", name, str(out)])
        if done.returncode or not out.exists():          # e.g. out of memory: the others still run
            return {"name": name, "error": f"failed (exit {done.returncode}), see the log above", "timing_ms": {}}
        return json.loads(out.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("photos", nargs="*", help="photo files (default: eval photos + latest uploads)")
    ap.add_argument("--model", default=config.FINAL_BG_MODEL or config.BG_MODEL, help="background model")
    ap.add_argument("--doc", default="ae-visa", help="document the photo was taken for (framing ignores it)")
    ap.add_argument("--row", nargs=2, metavar=("NAME", "JSON_OUT"), help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.row:                     # child process: one photo, its row as JSON
        name, out = args.row
        row = run_one(name, load_image(Path(args.photos[0]).read_bytes()), args.model,
                      studio_document(documents_from_disk()[args.doc]))
        Path(out).write_text(json.dumps(row, default=str), encoding="utf-8")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    inputs: list[tuple[str, bytes]] = []
    if args.photos:
        inputs = [(Path(p).stem, Path(p).read_bytes()) for p in args.photos]
    else:
        inputs = [(Path(n).stem, (BACKEND / "eval" / "photos" / n).read_bytes()) for n in EVAL_PHOTOS
                  if (BACKEND / "eval" / "photos" / n).exists()]
        inputs += latest_uploads()
    rows = []
    for name, data in inputs:
        print(f"== {name}")
        row = run_child(name, data, args)
        for k, v in row["timing_ms"].items():
            print(f"   {k:<26} {v / 1000:6.2f} s")
        if "report" in row:
            r = row["report"]
            print(f"   upscale x{r.get('upscale')} esrgan: {r.get('esrgan')}  gfpgan: {r.get('gfpgan')}  "
                  f"head {r['head_pct']} %  skin: {r.get('skin_source')}")
        rows.append(row)
    (OUT / "index.html").write_text(page(rows, args.model), encoding="utf-8")
    (OUT / "report.json").write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")
    print(f"-> {OUT / 'index.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
