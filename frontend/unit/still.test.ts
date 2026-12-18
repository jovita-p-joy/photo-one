// Framing check of a still photo (src/try/checks.ts framingCheck). Run: npm run test:unit
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {LIVE} from '../src/camera/config';
import type {FaceSample} from '../src/camera/liveChecks';
import {framingCheck} from '../src/try/checks';

/** A face whose head (hair to chin) is `pct` % of the long side, chin at `chinY`. */
function face(W: number, H: number, pct: number, chinY: number): FaceSample {
  const h = (pct / 100) * Math.max(W, H);
  const eyeY = chinY - h / LIVE.headFromEyeChin;
  return {faces: 1, rightEye: {x: W / 2 - 0.17 * h, y: eyeY}, leftEye: {x: W / 2 + 0.17 * h, y: eyeY}, chin: {x: W / 2, y: chinY}, yaw: 0, pitch: 0, blink: 0, light: null};
}

test("phone selfie at arm's length (head 40 % of a 3024x4032 photo) passes", () => {
  const c = framingCheck(face(3024, 4032, 40, 2400), 3024, 4032);
  assert.equal(c.passed, true, c.message_for_user);
});

test('far away = a hint (warn), not a block', () => {
  const c = framingCheck(face(3024, 4032, 10, 1500), 3024, 4032);
  assert.equal(c.passed, false);
  assert.equal(c.level, 'warn');
  assert.match(c.message_for_user, /arm's length/);
});

test('head cut off at the top or chin below the photo = blocking', () => {
  const top = framingCheck(face(3024, 4032, 60, 1800), 3024, 4032); // head 2419 px, top at -619
  assert.equal(top.passed, false);
  assert.equal(top.level, 'fail');
  const chin = framingCheck(face(3024, 4032, 40, 4100), 3024, 4032);
  assert.equal(chin.level, 'fail');
});
