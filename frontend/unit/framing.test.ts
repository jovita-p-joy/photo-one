// The demo's studio framing (src/try/framing.ts), the cut-out maths (src/try/matte.ts) and the
// print sheet layout (src/try/sheet.ts). Run: npm run test:unit
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {TRY} from '../src/try/config';
import {frame} from '../src/try/framing';
import {boxBlur, guidedCoefficients, half, sampleAt, smoothstep, upsample} from '../src/try/matte';
import {photoOnSheet, sheetLayout, sheetSize} from '../src/try/sheet';

const near = (a: number, b: number, tol: number, what: string) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a} not within ${tol} of ${b}`);

test('webcam photo at a normal distance keeps its own framing (3:4, full height)', () => {
  // 1920x1080, head 40 % of the height, hair top 25 % down: like the latest real upload.
  const f = frame({imgW: 1920, imgH: 1080, eyeX: 960, topY: 270, chinY: 702});
  assert.equal(f.zoomed, false);
  assert.equal(f.hint, null);
  near(f.h, 1080, 0.5, 'box height = photo height');
  near(f.w / f.h, 3 / 4, 1e-9, 'aspect');
  near(f.x + f.w / 2, 960, 1e-9, 'centred on the eyes');
  near(f.headPct, 40, 0.1, 'head %');
});

test('far-away phone photo zooms in to ~42 % with ~8 % above the hair', () => {
  // 3024x4032 (phone portrait), head 20 % of the height.
  const f = frame({imgW: 3024, imgH: 4032, eyeX: 1512, topY: 1000, chinY: 1000 + 806});
  assert.equal(f.zoomed, true);
  assert.equal(f.hint, null);
  near(f.headPct, TRY.framing.zoomTargetPct, 0.1, 'head %');
  near(((1000 - f.y) / f.h) * 100, TRY.studio.topMarginPct, 0.1, 'space above the hair %');
  assert.ok(f.y + f.h <= 4032 + 1e-6, 'never past the photo bottom');
});

test('far-away LOW-RES photo zooms only to the pixel limit and hints "closer"', () => {
  // 1280x720 webcam, head 20 % of the height: 42 % would need a 343 px crop (< 900 px limit).
  const f = frame({imgW: 1280, imgH: 720, eyeX: 640, topY: 200, chinY: 344});
  assert.equal(f.hint, 'closer');
  assert.equal(f.zoomed, false, 'the limit (900) is above the photo height (720): no zoom');
  near(f.h, 720, 0.5, 'full height kept');
  const g = frame({imgW: 1920, imgH: 2560, eyeX: 960, topY: 900, chinY: 1150}); // head 250 px
  assert.equal(g.hint, 'closer');
  near(g.h, TRY.framing.minCropHeightPx, 0.5, 'stops at the pixel limit');
});

test('too-close photo is never zoomed out below the photo: white only at top/sides, hint "back"', () => {
  // Head 60 % of a 1080 high photo, hair 2 % from the top.
  const f = frame({imgW: 1920, imgH: 1080, eyeX: 960, topY: 22, chinY: 22 + 648});
  assert.equal(f.hint, 'back');
  near(f.y + f.h, 1080, 0.5, 'bottom edge = photo bottom (no made-up body)');
  assert.ok(f.y < 0, 'white added above');
  near(((22 - f.y) / f.h) * 100, TRY.studio.topMarginPct, 0.1, 'space above the hair %');
  assert.ok(f.headPct > TRY.framing.backAbovePct, 'head stays big (no fake zoom-out)');
});

test('box blur keeps a constant image and averages a step', () => {
  const w = 9;
  const h = 3;
  const flat = new Float32Array(w * h).fill(0.4);
  assert.ok(boxBlur(flat, w, h, 2).every((v) => Math.abs(v - 0.4) < 1e-6));
  const step = new Float32Array(w * h).map((_, i) => (i % w >= 5 ? 1 : 0));
  const b = boxBlur(step, w, h, 1);
  near(b[4], 1 / 3, 1e-6, 'one of three is 1');
  near(b[5], 2 / 3, 1e-6, 'two of three are 1');
});

test('guided filter snaps a blurry mask to the guide edge', () => {
  // Guide: sharp edge at x = 20. Mask: a soft ramp around it. Result: much steeper at the edge.
  const w = 40;
  const h = 8;
  const I = new Float32Array(w * h).map((_, i) => (i % w >= 20 ? 0.9 : 0.1));
  const p = new Float32Array(w * h).map((_, i) => smoothstep(12, 28, i % w));
  const {A, B} = guidedCoefficients(I, p, w, h, 4, 1e-4);
  const q = (x: number) => A[4 * w + x] * I[4 * w + x] + B[4 * w + x];
  // Across the guide edge (x 19 -> 20) the result jumps far more than the soft ramp does.
  assert.ok(q(20) - q(19) > (p[4 * w + 20] - p[4 * w + 19]) * 3, `edge sharpened: ${q(19)} -> ${q(20)}`);
});

test('half + sampleAt round-trip a smooth gradient', () => {
  const w = 10;
  const h = 6;
  const src = new Float32Array(w * h).map((_, i) => (i % w) / (w - 1));
  const hf = half(src, w, h);
  for (const x of [1, 4, 8]) near(sampleAt(hf.data, hf.w, hf.h, w, h, x, 3), src[3 * w + x], 0.06, `x=${x}`);
});

test('print sheet: 4x6 in at 300 dpi holds 8 copies of a 30x40 mm photo', () => {
  assert.deepEqual(sheetSize(), {w: 1800, h: 1200});
  const {w, h} = photoOnSheet();
  assert.deepEqual({w, h}, {w: 354, h: 472});
  assert.deepEqual(sheetLayout(w, h), {cols: 4, rows: 2});
});

test('upsample matches sampleAt everywhere', () => {
  const sw = 7;
  const sh = 5;
  const src = new Float32Array(sw * sh).map((_, i) => Math.sin(i));
  const dw = 20;
  const dh = 13;
  const up = upsample(src, sw, sh, dw, dh);
  for (let y = 0; y < dh; y++) for (let x = 0; x < dw; x++) near(up[y * dw + x], sampleAt(src, sw, sh, dw, dh, x, y), 1e-5, `(${x},${y})`);
});
