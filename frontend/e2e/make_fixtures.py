"""Make the e2e test's fake camera from a real test photo.

Chrome can replace the webcam with a video file (--use-file-for-fake-video-capture), but only
in Y4M format (raw YUV 4:2:0 frames). This crops the photo to a portrait 3:4 frame around the
face (like a phone held upright) and writes a few identical frames.

Run with the backend's Python (it has Pillow):
    ..\\backend\\.venv\\Scripts\\python.exe e2e\\make_fixtures.py <photo.jpg> <out.y4m>
The photo is a real face, so it is not in git (see backend/tests/fixtures/README.md); the
output goes to e2e/.fixtures/, which is gitignored too.
"""
import sys
from pathlib import Path

from PIL import Image, ImageOps

W, H = 720, 960  # portrait 3:4, even sizes (4:2:0 halves both)
FRAMES = 5       # Chrome loops the file; a few frames are enough for a still subject


def main(src: str, out: str) -> None:
    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    # Largest 3:4 portrait crop, centred horizontally, from the top (keeps head room).
    ch = img.height
    cw = min(img.width, round(ch * W / H))
    left = (img.width - cw) // 2
    img = img.crop((left, 0, left + cw, ch)).resize((W, H), Image.LANCZOS)

    y, cb, cr = img.convert("YCbCr").split()
    half = (W // 2, H // 2)
    frame = y.tobytes() + cb.resize(half, Image.BILINEAR).tobytes() + cr.resize(half, Image.BILINEAR).tobytes()

    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as f:
        # Y4M header: size, 30 fps, progressive, square pixels, 4:2:0 chroma.
        f.write(f"YUV4MPEG2 W{W} H{H} F30:1 Ip A1:1 C420jpeg\n".encode())
        for _ in range(FRAMES):
            f.write(b"FRAME\n" + frame)
    print(f"wrote {out} ({W}x{H}, {FRAMES} frames)")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: make_fixtures.py <photo.jpg> <out.y4m>")
    main(sys.argv[1], sys.argv[2])
