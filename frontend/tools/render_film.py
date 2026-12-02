"""
Renders the Photo One scroll film: a portrait goes from a casual home photo
-> guided capture (oval + landmarks) -> studio background -> official crop.

Usage: python3 -I render.py <portrait.png> <out_dir> [--test]
Outputs: frames/d/cNNN.webp (1600x904), frames/m/cNNN.webp (1024x578),
         media/*.webp (960x1200 card images, print sheet).
"""
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy import ndimage

SRC, OUT = sys.argv[1], sys.argv[2]
TEST = "--test" in sys.argv

FPS = 6
DURATION = 20.0
FRAME_COUNT = int(DURATION * FPS) + 1  # 121

FONT_DIR = "/usr/share/fonts/opentype/inter/"
F_SEMI = FONT_DIR + "Inter-SemiBold.otf"
F_MED = FONT_DIR + "Inter-Medium.otf"

GREEN = (18, 184, 134)
AMBER = (245, 165, 36)
INK = (14, 23, 38)

# ---------------------------------------------------------------- subject
person = Image.open(SRC).convert("RGBA")
PW, PH = person.size
p_arr = np.asarray(person).astype(np.float32) / 255.0
p_rgb, p_a = p_arr[..., :3], p_arr[..., 3]

# Face geometry in portrait pixels (measured on the source photo).
FACE = dict(cx=512, cy=560, crown=172, chin=838, eye_y=532, eye_l=418, eye_r=605)

# ---------------------------------------------------------------- world
WW, WH = 3400, 1900
OX = WW // 2 - PW // 2          # portrait placed bottom-centre
OY = WH - PH


def P(x, y):
    """portrait px -> world px"""
    return x + OX, y + OY


def make_room():
    """Soft, out-of-focus living-room wall: the 'before' background."""
    yy, xx = np.mgrid[0:WH, 0:WW].astype(np.float32)
    base = np.zeros((WH, WW, 3), np.float32)
    top, bot = np.array([0.86, 0.80, 0.72]), np.array([0.70, 0.62, 0.53])
    k = (yy / WH)[..., None]
    base[:] = top * (1 - k) + bot * k
    # window light from the left
    win = np.exp(-(((xx - 350) / 900) ** 2 + ((yy - 700) / 900) ** 2))[..., None]
    base = base + win * np.array([0.16, 0.14, 0.09])
    img = Image.fromarray((np.clip(base, 0, 1) * 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    # window frame + curtain (left)
    d.rectangle([80, 180, 700, 1250], fill=(236, 232, 222))
    d.rectangle([110, 210, 380, 1220], fill=(246, 244, 238))
    d.rectangle([410, 210, 670, 1220], fill=(246, 244, 238))
    for i in range(7):
        d.rectangle([700 + i * 34, 120, 724 + i * 34, 1900], fill=(196, 168, 140) if i % 2 else (186, 156, 128))
    # framed picture
    d.rectangle([2420, 360, 2980, 780], fill=(92, 74, 60))
    d.rectangle([2450, 390, 2950, 750], fill=(120, 150, 160))
    d.ellipse([2580, 430, 2760, 610], fill=(232, 196, 130))
    # shelf + plants + books (right)
    d.rectangle([2300, 1080, 3400, 1120], fill=(120, 92, 70))
    for i, c in enumerate([(160, 80, 60), (60, 90, 120), (200, 170, 90), (90, 120, 80), (150, 140, 130)]):
        d.rectangle([2420 + i * 70, 900, 2480 + i * 70, 1080], fill=c)
    d.ellipse([2850, 820, 3150, 1090], fill=(70, 120, 70))
    d.ellipse([2950, 760, 3250, 1060], fill=(90, 140, 80))
    # door edge (far right) and lamp glow (left of subject)
    d.rectangle([3260, 0, 3400, 1900], fill=(150, 120, 96))
    glow = Image.new("L", (WW, WH), 0)
    ImageDraw.Draw(glow).ellipse([900, 300, 1250, 650], fill=255)
    glow = glow.filter(ImageFilter.GaussianBlur(120))
    img = Image.composite(Image.new("RGB", (WW, WH), (255, 226, 170)), img, glow.point(lambda v: v * 0.55))
    # sofa back along the bottom
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([200, 1500, 3200, 2100], 120, fill=(118, 132, 150))
    return img.filter(ImageFilter.GaussianBlur(16))


def build_worlds():
    room = np.asarray(make_room()).astype(np.float32) / 255.0
    white = np.ones((WH, WW, 3), np.float32)

    # subject mask in world space
    a = np.zeros((WH, WW), np.float32)
    a[OY:OY + PH, OX:OX + PW] = p_a

    # 'before' subject: warm cast + light falling off to the right
    rgb_before = p_rgb.copy()
    gx = np.linspace(1.06, 0.80, PW)[None, :, None]
    rgb_before = rgb_before * gx * np.array([1.06, 1.0, 0.86])
    rgb_before = np.clip(rgb_before, 0, 1)

    subj_b = np.zeros((WH, WW, 3), np.float32)
    subj_b[OY:OY + PH, OX:OX + PW] = rgb_before
    subj_a = np.zeros((WH, WW, 3), np.float32)
    subj_a[OY:OY + PH, OX:OX + PW] = p_rgb

    # hard shadow on the wall behind, offset right (removed in 'after')
    sh = ndimage.shift(a, (10, 70), order=1)
    sh = ndimage.gaussian_filter(sh, 28)
    room_sh = room * (1 - 0.32 * sh[..., None])

    A = a[..., None]
    before = room_sh * (1 - A) + subj_b * A
    after = white * (1 - A) + subj_a * A
    return before, after, a


BEFORE, AFTER, ALPHA = build_worlds()


# ---------------------------------------------------------------- timing
def ss(e0, e1, t):
    x = min(1.0, max(0.0, (t - e0) / (e1 - e0)))
    return x * x * (3 - 2 * x)


def lerp(a, b, k):
    return a + (b - a) * k


fcx, fcy = P(FACE["cx"], FACE["cy"])
# Camera keyframes: t, cx, cy, view height (world px). Face centred vertically,
# oval + status pill and the official-size labels always inside the frame.
CAM_D = [  # desktop, wide 2.18:1 frames (matches laptop browser windows)
    (0, fcx - 380, OY + 540, 900),
    (5, fcx, OY + 520, 960),
    (10, fcx, OY + 520, 960),
    (15, fcx, OY + 520, 960),
    (20, fcx, OY + 540, 1080),
]
CAM_M = [  # phones, tall 3:4 frames; hero face sits low, under the headline
    (0, fcx, OY + 430, 1000),
    (5, fcx, OY + 515, 980),
    (10, fcx, OY + 515, 980),
    (15, fcx, OY + 515, 980),
    (20, fcx, OY + 540, 1760),
]


def cam_at(t, cams=CAM_D):
    for i in range(len(cams) - 1):
        t0, *a = cams[i]
        t1, *b = cams[i + 1]
        if t <= t1:
            k = ss(t0, t1, t)
            return [lerp(x, y, k) for x, y in zip(a, b)]
    return cams[-1][1:]


# ---------------------------------------------------------------- face overlays (portrait px)
def ellipse_pts(cx, cy, rx, ry, a0, a1, n):
    return [(cx + rx * math.cos(math.radians(a)), cy + ry * math.sin(math.radians(a)))
            for a in np.linspace(a0, a1, n)]


LANDMARKS = (
    ellipse_pts(512, 575, 212, 268, 8, 172, 17)            # jaw
    + ellipse_pts(415, 482, 58, 14, 195, 345, 5)            # left brow
    + ellipse_pts(608, 482, 58, 14, 195, 345, 5)            # right brow
    + ellipse_pts(FACE["eye_l"], FACE["eye_y"], 34, 11, 0, 330, 8)
    + ellipse_pts(FACE["eye_r"], FACE["eye_y"], 34, 11, 0, 330, 8)
    + [(512, 560), (512, 595), (512, 628), (482, 652), (512, 660), (542, 652)]  # nose
    + ellipse_pts(514, 716, 68, 18, 0, 330, 10)             # lips
)
JAW = LANDMARKS[:17]

OVAL = dict(cx=512, cy=545, rx=238, ry=318)

# official crop: head (crown->chin) = 34/45 of height
HEAD = FACE["chin"] - FACE["crown"]
RH = HEAD / (34 / 45)
RW = RH * 35 / 45
RT = FACE["crown"] - (RH - HEAD) * 0.42
RECT = (FACE["cx"] - RW / 2, RT, FACE["cx"] + RW / 2, RT + RH)


def font(path, size):
    return ImageFont.truetype(path, max(8, int(size)))


def render(t, W, H, cam=None, wipe_override=None, s=2, sc=1.0, cams=CAM_D):
    cx, cy, vh = cam or cam_at(t, cams)
    vw = vh * W / H
    x0, y0 = cx - vw / 2, cy - vh / 2

    def crop(world):
        xs = np.clip(np.linspace(x0, x0 + vw, W), 0, WW - 1)
        ys = np.clip(np.linspace(y0, y0 + vh, H), 0, WH - 1)
        return ndimage.map_coordinates(
            world, [ys[:, None].repeat(W, 1), xs[None, :].repeat(H, 0)], order=1, mode="nearest")

    # background / subject: before -> after via a left-to-right sweep
    w = ss(10.8, 14.2, t) if wipe_override is None else wipe_override
    b = np.stack([crop(BEFORE[..., c]) for c in range(3)], -1)
    a = np.stack([crop(AFTER[..., c]) for c in range(3)], -1)
    edge = lerp(-0.12, 1.12, w) * W
    xs = np.arange(W)[None, :, None]
    m = np.clip((edge - xs) / (0.06 * W) + 0.5, 0, 1)
    img = b * (1 - m) + a * m
    base = Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).convert("RGBA")

    # overlays at s x resolution for smooth lines
    ov = Image.new("RGBA", (W * s, H * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    k = W * s / vw

    def O(px, py):  # portrait px -> overlay px
        wx, wy = P(px, py)
        return ((wx - x0) * k, (wy - y0) * k)

    # scan line during the sweep
    if 0 < w < 1:
        ex = edge * s
        for i, al in enumerate([60, 120, 230]):
            wd = (3 - i) * 5 * s
            d.rectangle([ex - wd, 0, ex + wd, H * s], fill=GREEN + (al // 3,))
        d.rectangle([ex - s, 0, ex + s, H * s], fill=(255, 255, 255, 230))

    oval_a = ss(1.5, 4.0, t) * (1 - ss(10.3, 11.2, t))
    green = ss(6.0, 8.0, t)
    ring = ss(7.5, 9.8, t)
    land_a = ss(2.5, 4.5, t) * (1 - ss(9.0, 10.4, t))

    if oval_a > 0.01:
        cxo, cyo = O(OVAL["cx"], OVAL["cy"])
        rx, ry = OVAL["rx"] * k, OVAL["ry"] * k
        pad = 16 * s
        # veil outside the oval
        veil = Image.new("L", ov.size, int(110 * oval_a))
        ImageDraw.Draw(veil).ellipse([cxo - rx, cyo - ry, cxo + rx, cyo + ry], fill=0)
        ov = Image.composite(Image.new("RGBA", ov.size, (250, 250, 248, 255)), ov, veil)
        d = ImageDraw.Draw(ov)
        col = tuple(int(lerp(AMBER[i], GREEN[i], green)) for i in range(3))
        d.ellipse([cxo - rx, cyo - ry, cxo + rx, cyo + ry], outline=col + (int(255 * oval_a),), width=int(4 * s))
        if ring > 0:
            d.arc([cxo - rx - pad, cyo - ry - pad, cxo + rx + pad, cyo + ry + pad],
                  -90, -90 + 360 * ring, fill=GREEN + (int(255 * oval_a),), width=int(6 * s))
        # status pill above the oval
        msg = "Move a little closer" if t < 6.8 else ("Hold still" if t < 9.7 else "Captured")
        pcol = AMBER if t < 6.8 else GREEN
        f = font(F_SEMI, 21 * s * sc)
        tw = d.textlength(msg, font=f)
        ph, pw = 44 * s * sc, tw + 52 * s * sc
        py = cyo - ry - ph - 30 * s * sc
        d.rounded_rectangle([cxo - pw / 2, py, cxo + pw / 2, py + ph], ph / 2, fill=pcol + (int(235 * oval_a),))
        d.text((cxo, py + ph / 2), msg, font=f, fill=(255, 255, 255, int(255 * oval_a)), anchor="mm")

    if land_a > 0.01:
        r = 2.6 * s * sc
        jaw = [O(*p) for p in JAW]
        d.line(jaw, fill=(255, 255, 255, int(110 * land_a)), width=max(1, int(1.2 * s)))
        for p in LANDMARKS:
            x, y = O(*p)
            d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, int(230 * land_a)),
                      outline=GREEN + (int(200 * land_a),))

    # shutter flash
    fl = max(0.0, 1 - abs(t - 9.75) / 0.25) * 0.55
    if fl > 0:
        ov = Image.alpha_composite(ov, Image.new("RGBA", ov.size, (255, 255, 255, int(255 * fl))))
        d = ImageDraw.Draw(ov)

    # official-size stage
    pa = ss(15.4, 17.5, t)
    ga = ss(17.0, 19.2, t)
    ba = ss(18.5, 19.6, t)
    if pa > 0.01:
        l, tp = O(RECT[0], RECT[1])
        rr, bt = O(RECT[2], RECT[3])
        mask = Image.new("L", ov.size, int(205 * pa))
        ImageDraw.Draw(mask).rectangle([l, tp, rr, bt], fill=0)
        ov = Image.composite(Image.new("RGBA", ov.size, (236, 233, 227, 255)), ov, mask)
        d = ImageDraw.Draw(ov)
        d.rectangle([l, tp, rr, bt], outline=INK + (int(200 * pa),), width=max(1, int(1.5 * s)))
        cm = 22 * s * sc
        for (x, y, dx, dy) in [(l, tp, -1, -1), (rr, tp, 1, -1), (l, bt, -1, 1), (rr, bt, 1, 1)]:
            d.line([(x + dx * 6 * s, y), (x + dx * cm, y)], fill=INK + (int(220 * pa),), width=int(1.5 * s))
            d.line([(x, y + dy * 6 * s), (x, y + dy * cm)], fill=INK + (int(220 * pa),), width=int(1.5 * s))
        fs = font(F_MED, 19 * s * sc)
        d.text(((l + rr) / 2, tp - 16 * s * sc), "35 × 45 mm", font=fs, fill=INK + (int(230 * pa),), anchor="mb")
        if ga > 0.01:
            _, yc = O(0, FACE["crown"])
            _, yn = O(0, FACE["chin"])
            _, ye = O(0, FACE["eye_y"])
            gx = rr + 26 * s * sc
            al = int(255 * ga)
            d.line([(gx, yc), (gx, yn)], fill=GREEN + (al,), width=int(2 * s))
            for yy in (yc, yn):
                d.line([(gx - 8 * s, yy), (gx + 8 * s, yy)], fill=GREEN + (al,), width=int(2 * s))
                d.line([(rr - 60 * s * sc, yy), (gx - 10 * s, yy)], fill=GREEN + (int(al * 0.6),), width=max(1, int(s)))
            d.text((gx + 14 * s, (yc + yn) / 2), "Head\n34 mm", font=fs, fill=INK + (al,), anchor="lm")
            # eye line (dashed)
            x = l
            while x < rr:
                d.line([(x, ye), (min(x + 10 * s, rr), ye)], fill=GREEN + (int(al * 0.8),), width=max(1, int(s)))
                x += 18 * s
            d.text((l - 16 * s, ye), "Eye line", font=fs, fill=INK + (int(al * 0.9),), anchor="rm")
        if ba > 0.01:
            fb = font(F_SEMI, 20 * s * sc)
            msg = "✓  Meets official rules"
            tw = d.textlength(msg, font=fb)
            bh, bw = 46 * s * sc, tw + 48 * s * sc
            by = bt + 18 * s * sc
            cxm = (l + rr) / 2
            d.rounded_rectangle([cxm - bw / 2, by, cxm + bw / 2, by + bh], bh / 2, fill=GREEN + (int(240 * ba),))
            d.text((cxm, by + bh / 2), msg, font=fb, fill=(255, 255, 255, int(255 * ba)), anchor="mm")

    ov = ov.resize((W, H), Image.LANCZOS)
    return Image.alpha_composite(base, ov).convert("RGB")


def passport_crop(px=413):
    """The finished photo itself (after world, official rect)."""
    l, tp = P(RECT[0], RECT[1])
    r, b = P(RECT[2], RECT[3])
    im = Image.fromarray((np.clip(AFTER, 0, 1) * 255).astype(np.uint8))
    return im.crop((int(l), int(tp), int(r), int(b))).resize((px, int(px * 45 / 35)), Image.LANCZOS)


def print_sheet(W=960, H=1200):
    bg = Image.new("RGB", (W, H), (233, 230, 224))
    paper_w, paper_h = 720, 1080                    # 4x6 in portrait
    paper = Image.new("RGB", (paper_w, paper_h), (255, 255, 255))
    pw = 240
    photo = passport_crop(pw)
    ph = photo.height
    gap = 28
    gx = (paper_w - 2 * pw - gap) // 2
    gy = (paper_h - 3 * ph - 2 * gap) // 2
    dp = ImageDraw.Draw(paper)
    for r in range(3):
        for c in range(2):
            x, y = gx + c * (pw + gap), gy + r * (ph + gap)
            paper.paste(photo, (x, y))
            for (ax, ay) in [(x, y), (x + pw, y), (x, y + ph), (x + pw, y + ph)]:
                dp.line([(ax - 10, ay), (ax + 10, ay)], fill=(170, 170, 170), width=1)
                dp.line([(ax, ay - 10), (ax, ay + 10)], fill=(170, 170, 170), width=1)
    dp.text((paper_w / 2, paper_h - 22), "PHOTO ONE  ·  6 × 35×45 mm  ·  4×6 in", font=font(F_MED, 15), fill=(150, 150, 150), anchor="mm")
    shadow = Image.new("L", (W, H), 0)
    ox, oy = (W - paper_w) // 2, (H - paper_h) // 2
    ImageDraw.Draw(shadow).rectangle([ox + 8, oy + 18, ox + paper_w + 8, oy + paper_h + 18], fill=90)
    shadow = shadow.filter(ImageFilter.GaussianBlur(22))
    bg = Image.composite(Image.new("RGB", (W, H), (190, 186, 178)), bg, shadow)
    bg.paste(paper, (ox, oy))
    return bg


def portrait_cam(t, zoom_vh):
    cx, cy, _ = cam_at(t)
    return (cx, cy, zoom_vh)


if __name__ == "__main__":
    os.makedirs(f"{OUT}/frames/d", exist_ok=True)
    os.makedirs(f"{OUT}/frames/m", exist_ok=True)
    os.makedirs(f"{OUT}/media", exist_ok=True)
    idx = range(0, FRAME_COUNT, 30) if TEST else range(FRAME_COUNT)
    for i in idx:
        t = i / FPS
        render(t, 1600, 734, sc=1.0, cams=CAM_D).save(f"{OUT}/frames/d/c{i + 1:03d}.webp", quality=76, method=4)
        render(t, 720, 960, sc=1.55, cams=CAM_M).save(f"{OUT}/frames/m/c{i + 1:03d}.webp", quality=72, method=4)
        print("frame", i + 1, flush=True)
    # Wide step images (cards + "Get it right" section), 5:3
    render(10.0, 1200, 720, cam=(fcx, OY + 515, 1000), sc=0.9).save(f"{OUT}/media/step-capture.webp", quality=85)
    render(12.4, 1200, 720, cam=(fcx, OY + 520, 1000), wipe_override=0.5, sc=0.9).save(f"{OUT}/media/step-clean.webp", quality=85)
    render(20.0, 1200, 720, cam=(fcx, OY + 540, 1150), sc=0.9).save(f"{OUT}/media/step-size.webp", quality=85)
    print_sheet().save(f"{OUT}/media/print-sheet.webp", quality=88)
    passport_crop(826).save(f"{OUT}/media/passport.webp", quality=90)
    print("done")
