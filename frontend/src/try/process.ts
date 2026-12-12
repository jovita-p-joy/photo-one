/**
 * The demo's whole pipeline, in the browser: photo -> checks -> cut-out on white -> studio
 * framing -> light finish -> digital JPEG + 4x6 print sheet. Nothing leaves the device.
 *
 * Order (each step's reason is in its module):
 * 1. decode (EXIF rotation applied by the browser), long side <= TRY.maxSidePx;
 * 2. face landmarks + the still checks (checks.ts); no single face = stop here;
 * 3. a first framing from a rough hair top (landmarks), to know which part of the photo to
 *    segment: the segmenter then sees the person large, not a whole wide frame in 256 px;
 * 4. segment that part; the real top of the hair (or head covering) from the mask; final framing;
 * 5. at output size: guided-filter alpha, edge colour clean-up, finish, composite on white,
 *    light sharpening (matte.ts, finish.ts);
 * 6. JPEG files.
 */
import type {Check, Pt} from '../camera/liveChecks';
import type {FaceTracker} from '../camera/faceTracker';
import type {GuideRules} from '../camera/rules';
import {blocking, stillChecks} from './checks';
import {TRY} from './config';
import {exposure, gainTables, luma, whiteBalance} from './finish';
import {frame, type Framing} from './framing';
import {foregroundColour, guidedCoefficients, half, sampleAt, smoothstep, upsample} from './matte';
import type {Segmenter} from './models';
import {drawSheet} from './sheet';

// Landmark numbers (same as faceTracker.ts / backend engine/face.py).
const FOREHEAD_TOP = 10;
const CHIN = 152;
const FACE_EDGE_RIGHT = 234;
const FACE_EDGE_LEFT = 454;

export type DemoResult = {
  checks: Check[];
  /** Set only when no blocking check failed. */
  out: {
    digital: Blob;
    sheet: Blob;
    framing: Framing;
    /** Hint about the framing (from far away / too close), or null. */
    hint: string | null;
  } | null;
  timings: Record<string, number>;
};

export class PhotoError extends Error {}

const HINTS = {
  closer: 'Taken from quite far away — move a little closer for a sharper photo.',
  back: 'Taken quite close — move back a little so your shoulders show.',
};

export async function processPhoto(blob: Blob, tracker: FaceTracker, seg: Segmenter, rules: GuideRules): Promise<DemoResult> {
  const timings: Record<string, number> = {};
  let t = performance.now();
  const lap = (name: string) => {
    const now = performance.now();
    timings[name] = Math.round(now - t);
    t = now;
  };

  // 1. Decode.
  const src = await decode(blob);
  const W = src.width;
  const H = src.height;
  lap('decode');

  // 2. Face + checks.
  const {sample, landmarks} = await tracker.detectImage(src);
  const checks = stillChecks(sample, W, H, rules);
  lap('face');
  if (blocking(checks).length || landmarks.length === 0) return {checks, out: null, timings};

  const eyeX = (sample.rightEye.x + sample.leftEye.x) / 2;
  const chinY = landmarks[CHIN].y;
  const foreheadY = landmarks[FOREHEAD_TOP].y;
  const faceH = chinY - foreheadY;
  const faceW = Math.abs(landmarks[FACE_EDGE_LEFT].x - landmarks[FACE_EDGE_RIGHT].x);

  // 3. Rough hair top (MediaPipe's landmark 10 is on the upper forehead) -> region to segment.
  const roughTop = foreheadY - 0.45 * faceH;
  const f0 = frame({imgW: W, imgH: H, eyeX, topY: roughTop, chinY});
  // The framed box plus a margin; its top also reaches well above the rough hair top (tall
  // hair, a head covering). Top and bottom set separately, so raising the top never shortens
  // the bottom (that would cut the body off with a straight white line).
  const pad = TRY.matte.regionPadShare * f0.h;
  const top = Math.min(f0.y, roughTop - 0.6 * faceH) - pad;
  const bottom = f0.y + f0.h + pad;
  const region = clipRect({x: f0.x - pad, y: top, w: f0.w + 2 * pad, h: bottom - top}, W, H);

  // 4. Segment the region; person confidence at the segmenter's input size.
  const mask = segment(seg, src, region);
  lap('segment');
  const topY = hairTop(mask, region, eyeX, faceW, foreheadY, faceH) ?? roughTop;
  const framing = frame({imgW: W, imgH: H, eyeX, topY, chinY});

  // 5. Everything at output size.
  const canvas = render(src, mask, region, framing, landmarks);
  lap('render');

  // 6. Files.
  const digital = await toJpeg(canvas, TRY.digital.jpegQuality);
  const sheet = await withDpi(await toJpeg(drawSheet(canvas, 'Photo One demo · studio portrait · not for official applications'), TRY.sheet.jpegQuality), TRY.sheet.dpi);
  lap('files');
  return {checks, out: {digital, sheet, framing, hint: framing.hint ? HINTS[framing.hint] : null}, timings};
}

// ------------------------------------------------------------------ steps

async function decode(blob: Blob): Promise<HTMLCanvasElement> {
  let bmp: ImageBitmap;
  try {
    // imageOrientation 'from-image': phone photos come out the right way up (EXIF rotation).
    bmp = await createImageBitmap(blob, {imageOrientation: 'from-image'});
  } catch {
    throw new PhotoError("This photo can't be opened in this browser. Please choose a JPEG or PNG (on an iPhone, photos are converted for you).");
  }
  const s = Math.min(1, TRY.maxSidePx / Math.max(bmp.width, bmp.height));
  const c = document.createElement('canvas');
  c.width = Math.round(bmp.width * s);
  c.height = Math.round(bmp.height * s);
  const g = c.getContext('2d', {willReadFrequently: true})!;
  g.imageSmoothingQuality = 'high';
  g.drawImage(bmp, 0, 0, c.width, c.height);
  bmp.close();
  return c;
}

type Rect = {x: number; y: number; w: number; h: number};
type Mask = {conf: Float32Array; w: number; h: number};

function clipRect(r: Rect, W: number, H: number): Rect {
  const x0 = Math.max(0, Math.floor(r.x));
  const y0 = Math.max(0, Math.floor(r.y));
  const x1 = Math.min(W, Math.ceil(r.x + r.w));
  const y1 = Math.min(H, Math.ceil(r.y + r.h));
  return {x: x0, y: y0, w: x1 - x0, h: y1 - y0};
}

/** Person confidence (0-1) over `region`, at the segmenter input size. Multiclass model:
 *  1 - background (so hair, skin, clothes and accessories such as a head covering all count
 *  as person); light model: its one person mask. */
function segment(seg: Segmenter, src: HTMLCanvasElement, region: Rect): Mask {
  const s = Math.min(1, TRY.matte.segInputPx / Math.max(region.w, region.h));
  const c = document.createElement('canvas');
  c.width = Math.max(1, Math.round(region.w * s));
  c.height = Math.max(1, Math.round(region.h * s));
  c.getContext('2d')!.drawImage(src, region.x, region.y, region.w, region.h, 0, 0, c.width, c.height);
  const r = seg.segmenter.segment(c);
  try {
    const masks = r.confidenceMasks ?? [];
    if (!masks.length) throw new Error('no mask');
    const m = seg.kind === 'multiclass' ? masks[0] : masks[masks.length - 1];
    const data = m.getAsFloat32Array(); // a view into MediaPipe's memory: copied below
    const conf = new Float32Array(data.length);
    for (let i = 0; i < data.length; i++) conf[i] = seg.kind === 'multiclass' ? 1 - data[i] : data[i];
    return {conf, w: m.width, h: m.height};
  } finally {
    r.close();
  }
}

/** Top of the hair (or head covering), photo pixels: the first mask row, above the forehead,
 *  where most of a band over the face is person. null if not found. */
function hairTop(mask: Mask, region: Rect, eyeX: number, faceW: number, foreheadY: number, faceH: number): number | null {
  const sx = mask.w / region.w;
  const sy = mask.h / region.h;
  const c0 = Math.max(0, Math.floor((eyeX - faceW * 0.3 - region.x) * sx));
  const c1 = Math.min(mask.w - 1, Math.ceil((eyeX + faceW * 0.3 - region.x) * sx));
  const rowMin = Math.max(0, Math.floor((foreheadY - 1.5 * faceH - region.y) * sy));
  const rowMax = Math.min(mask.h - 1, Math.floor((foreheadY - region.y) * sy));
  if (c1 <= c0) return null;
  for (let row = rowMin; row <= rowMax; row++) {
    let n = 0;
    for (let col = c0; col <= c1; col++) if (mask.conf[row * mask.w + col] > TRY.matte.hairTopConf) n++;
    if (n >= 0.25 * (c1 - c0 + 1)) return region.y + row / sy;
  }
  return null;
}

/** The finished photo at the digital size: cut-out, finish and composite on white. */
function render(src: HTMLCanvasElement, mask: Mask, region: Rect, f: Framing, landmarks: Pt[]): HTMLCanvasElement {
  const OW = TRY.digital.width;
  const OH = TRY.digital.height;
  const k = OH / f.h; // photo pixels -> output pixels
  const n = OW * OH;

  // Photo at output size; outside the photo stays transparent (alpha 0 = "no photo here").
  const out = document.createElement('canvas');
  out.width = OW;
  out.height = OH;
  const g = out.getContext('2d', {willReadFrequently: true})!;
  g.imageSmoothingQuality = 'high';
  g.drawImage(src, -f.x * k, -f.y * k, src.width * k, src.height * k);
  const img = g.getImageData(0, 0, OW, OH);
  const px = img.data;

  // Mask at output size: drawn scaled up by the canvas (bilinear), 0 outside the region.
  const mc = document.createElement('canvas');
  mc.width = mask.w;
  mc.height = mask.h;
  const mctx = mc.getContext('2d')!;
  const mimg = mctx.createImageData(mask.w, mask.h);
  for (let i = 0; i < mask.conf.length; i++) mimg.data[i * 4 + 3] = Math.round(mask.conf[i] * 255);
  mctx.putImageData(mimg, 0, 0);
  g.clearRect(0, 0, OW, OH);
  g.drawImage(mc, (region.x - f.x) * k, (region.y - f.y) * k, region.w * k, region.h * k);
  const mpx = g.getImageData(0, 0, OW, OH).data;

  // Guide (grey) and coarse alpha; no photo = white guide, alpha 0.
  const inside = new Float32Array(n);
  const grey = new Float32Array(n);
  const coarse = new Float32Array(n);
  for (let i = 0, j = 0; i < n; i++, j += 4) {
    inside[i] = px[j + 3] / 255;
    grey[i] = inside[i] > 0 ? luma(px[j], px[j + 1], px[j + 2]) / 255 : 1;
    coarse[i] = (mpx[j + 3] / 255) * inside[i];
  }

  // Fast guided filter: coefficients at half size, applied at full size.
  const gh = half(grey, OW, OH);
  const ph = half(coarse, OW, OH);
  const r = Math.max(2, Math.round((TRY.matte.guidedRadiusShare * OH) / 2));
  const {A, B} = guidedCoefficients(gh.data, ph.data, gh.w, gh.h, r, TRY.matte.guidedEps);
  const Af = upsample(A, gh.w, gh.h, OW, OH);
  const Bf = upsample(B, gh.w, gh.h, OW, OH);
  const alpha = new Float32Array(n);
  for (let i = 0; i < n; i++) alpha[i] = smoothstep(TRY.matte.alphaLo, TRY.matte.alphaHi, Af[i] * grey[i] + Bf[i]) * inside[i];

  // Nearby person colour (half size) for edge pixels.
  const ah = half(alpha, OW, OH);
  const chans = [0, 1, 2].map((c) => {
    const ch = new Float32Array(n);
    for (let i = 0; i < n; i++) ch[i] = px[i * 4 + c];
    return half(ch, OW, OH).data;
  });
  const rd = Math.max(2, Math.round((TRY.matte.decontamRadiusShare * OH) / 2));
  const fg = chans.map((ch) => foregroundColour(ch, ah.data, ah.w, ah.h, rd));

  // Finish measurements: the wall (for white balance), the face (exposure), the person (contrast).
  const wall = meanWhere(px, n, (i) => inside[i] > 0.99 && alpha[i] < 0.05);
  const wb = whiteBalance(wall);
  const tables = gainTables(wb); // white balance only: the face is measured after it
  const faceBox = innerFace(landmarks, f, k);
  let faceSum = 0;
  let faceN = 0;
  for (let y = faceBox.y0; y < faceBox.y1; y += 2) {
    for (let x = faceBox.x0; x < faceBox.x1; x += 2) {
      const j = (y * OW + x) * 4;
      faceSum += luma(tables[0][px[j]], tables[1][px[j + 1]], tables[2][px[j + 2]]);
      faceN++;
    }
  }
  const expo = exposure(faceN ? faceSum / faceN : null);
  const lut = gainTables([wb[0] * expo, wb[1] * expo, wb[2] * expo]);
  const person = meanWhere(px, n, (i) => alpha[i] > 0.5);
  const mean = person ? person.map((v, c) => lut[c][Math.round(v)]) : [128, 128, 128];
  const con = 1 + TRY.finish.contrast;

  // Composite: edge colour clean-up, gains, contrast, then over white.
  const comp = new Float32Array(n * 3);
  for (let y = 0, i = 0; y < OH; y++) {
    for (let x = 0; x < OW; x++, i++) {
      const a = alpha[i];
      const j = i * 4;
      for (let c = 0; c < 3; c++) {
        let v = 255;
        if (a > 0.002) {
          let col = px[j + c];
          if (a < 0.98) {
            const fgc = sampleAt(fg[c], ah.w, ah.h, OW, OH, x, y);
            col = fgc + (col - fgc) * smoothstep(0.6, 0.98, a);
          }
          let fin = lut[c][Math.min(255, Math.max(0, Math.round(col)))];
          fin = mean[c] + (fin - mean[c]) * con;
          v = fin * a + 255 * (1 - a);
        }
        comp[i * 3 + c] = v;
      }
    }
  }

  // Light sharpening of the person: unsharp mask with a 3x3 mean, weighted by alpha.
  const amt = TRY.finish.sharpen;
  for (let y = 0, i = 0; y < OH; y++) {
    for (let x = 0; x < OW; x++, i++) {
      const j = i * 4;
      const a = alpha[i];
      for (let c = 0; c < 3; c++) {
        let v = comp[i * 3 + c];
        if (a > 0.5 && amt > 0 && x > 0 && y > 0 && x < OW - 1 && y < OH - 1) {
          let s = 0;
          for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) s += comp[(i + dy * OW + dx) * 3 + c];
          v += amt * a * (v - s / 9);
        }
        px[j + c] = v; // Uint8ClampedArray: rounds and clamps
      }
      px[j + 3] = 255;
    }
  }
  g.putImageData(img, 0, 0);
  return out;
}

/** Mean RGB of the pixels where `pick` is true (every 3rd pixel, enough for a mean); null if none. */
function meanWhere(px: Uint8ClampedArray, n: number, pick: (i: number) => boolean): [number, number, number] | null {
  let r = 0;
  let gg = 0;
  let b = 0;
  let m = 0;
  for (let i = 0; i < n; i += 3) {
    if (!pick(i)) continue;
    r += px[i * 4];
    gg += px[i * 4 + 1];
    b += px[i * 4 + 2];
    m++;
  }
  return m > 200 ? [r / m, gg / m, b / m] : null;
}

/** Inner face box (cheek to cheek, forehead to chin, shrunk 15 %) in output pixels. */
function innerFace(lm: Pt[], f: Framing, k: number) {
  const xs = [lm[FACE_EDGE_RIGHT].x, lm[FACE_EDGE_LEFT].x].map((v) => (v - f.x) * k);
  const ys = [lm[FOREHEAD_TOP].y, lm[CHIN].y].map((v) => (v - f.y) * k);
  const [x0, x1] = [Math.min(...xs), Math.max(...xs)];
  const [y0, y1] = ys;
  const dx = (x1 - x0) * 0.15;
  const dy = (y1 - y0) * 0.15;
  const clamp = (v: number, hi: number) => Math.min(Math.max(Math.round(v), 0), hi);
  return {
    x0: clamp(x0 + dx, TRY.digital.width),
    x1: clamp(x1 - dx, TRY.digital.width),
    y0: clamp(y0 + dy, TRY.digital.height),
    y1: clamp(y1 - dy, TRY.digital.height),
  };
}

function toJpeg(c: HTMLCanvasElement, quality: number): Promise<Blob> {
  return new Promise((ok, fail) => c.toBlob((b) => (b ? ok(b) : fail(new Error('could not save the photo'))), 'image/jpeg', quality));
}

/**
 * Write the print resolution into the JPEG's JFIF header (canvas JPEGs say "no unit"), so a
 * print dialog sizes the 1800 x 1200 sheet as 6 x 4 inches. Only when the file starts with the
 * standard JFIF APP0 segment; otherwise the file is returned unchanged.
 */
async function withDpi(jpeg: Blob, dpi: number): Promise<Blob> {
  const b = new Uint8Array(await jpeg.arrayBuffer());
  const jfif = b[2] === 0xff && b[3] === 0xe0 && String.fromCharCode(b[6], b[7], b[8], b[9]) === 'JFIF';
  if (!jfif) return jpeg;
  b[13] = 1; // units: dots per inch
  b[14] = b[16] = dpi >> 8; // X and Y density, big-endian
  b[15] = b[17] = dpi & 0xff;
  return new Blob([b], {type: 'image/jpeg'});
}
