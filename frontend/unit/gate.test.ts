// MODNet gate (src/try/matte.ts gateMatte, maxFilter). Run: npm run test:unit
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {gateMatte, maxFilter} from '../src/try/matte';

test('max filter widens a single bright pixel to a (2r+1) square', () => {
  const w = 9;
  const h = 9;
  const src = new Float32Array(w * h);
  src[4 * w + 4] = 0.7;
  const d = maxFilter(src, w, h, 2);
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) assert.equal(d[y * w + x], Math.abs(x - 4) <= 2 && Math.abs(y - 4) <= 2 ? src[4 * w + 4] : 0, `${x},${y}`);
});

test('gate removes matte far from the person and keeps it next to the person', () => {
  // A 40 x 10 strip: person (selfie model) on x < 20; MODNet says person on x < 20 AND an
  // object (sofa) at x >= 30. Hair just outside the person mask (x = 20-21) must survive.
  const w = 40;
  const h = 10;
  const person = new Float32Array(w * h).map((_, i) => (i % w < 20 ? 0.95 : 0.02));
  const matte = new Float32Array(w * h).map((_, i) => (i % w < 22 || i % w >= 30 ? 1 : 0));
  const a = gateMatte(matte, person, w, h, 0.3, 0.7, 3, 1);
  const at = (x: number) => a[5 * w + x];
  assert.equal(at(5), 1, 'inside the person');
  assert.ok(at(21) > 0.6, `hair beside the person kept (${at(21)})`);
  assert.equal(at(35), 0, 'the sofa is gone');
  assert.ok(a.every((v) => v >= 0 && v <= 1));
});

test('gate never adds alpha the matte does not have', () => {
  const w = 16;
  const h = 4;
  const person = new Float32Array(w * h).fill(1);
  const matte = new Float32Array(w * h).map((_, i) => (i % w) / 15);
  const a = gateMatte(matte, person, w, h, 0.3, 0.7, 2, 1);
  for (let i = 0; i < w * h; i++) assert.ok(a[i] <= matte[i] + 1e-6);
});
