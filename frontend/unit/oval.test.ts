// The camera oval and the distance check (src/camera/config.ts LIVE.oval), on a fake camera
// frame: a person at a normal laptop distance (head = 50 % of the dashed frame) must pass.
// Run: npm run test:unit
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {LIVE} from '../src/camera/config';
import {guideFor, runChecks, type FaceSample, type Guide} from '../src/camera/liveChecks';
import type {GuideRules} from '../src/camera/rules';

const W = 1280;
const H = 720; // a laptop webcam frame

// The in-passport rule (head 80-85 % of a square photo), with and without demo studio mode.
const passport: GuideRules = {
  slug: 'in-passport', name: 'Indian Passport', headPct: 82.5, headPctRange: [80, 85], aspect: 1,
  outputHeightPx: 602, editsAllowed: true, eyesOpenRequired: true, poseRelaxed: false, tips: [],
  source: 'api', studio: null, background: '#FFFFFF',
};
const studio: GuideRules = {
  ...passport, aspect: 3 / 4, outputHeightPx: 1800,
  studio: {headPct: 40, headPctMax: 80, topMarginPct: 8, closerPct: 20, backPct: 50, roomHeadPct: 42},
};

/** A face whose head (hair top to chin) is `pct` % of the dashed frame, centred on the oval. */
function faceAt(g: Guide, pct: number): FaceSample {
  const h = (pct / 100) * g.crop.h;
  const chinY = g.oval.cy + h / 2;
  const eyeY = chinY - h / LIVE.headFromEyeChin; // headHeight = headFromEyeChin x eyes-to-chin
  return {faces: 1, rightEye: {x: g.oval.cx - 0.17 * h, y: eyeY}, leftEye: {x: g.oval.cx + 0.17 * h, y: eyeY},
    chin: {x: g.oval.cx, y: chinY}, yaw: 0, pitch: 0, blink: 0, light: null};
}

function sizeCheck(rules: GuideRules, pct: number) {
  const g = guideFor(W, H, rules, 'selfie');
  const s = faceAt(g, pct);
  const checks = runChecks(s, [s, s, s, s, s], g, rules);
  return {g, checks, size: checks.find((c) => c.id === 'face_size')!};
}

for (const [name, rules] of [['document', passport], ['studio', studio]] as const) {
  test(`${name}: the oval is 55 % of the dashed frame, centred slightly above the middle`, () => {
    const {g} = sizeCheck(rules, 50);
    assert.ok(Math.abs(2 * g.oval.ry / g.crop.h - 0.55) < 1e-9);
    assert.ok(Math.abs((g.oval.cy - g.crop.y) / g.crop.h - 0.45) < 1e-9);
  });

  test(`${name}: head at 50 % of the dashed frame passes, no "move closer"`, () => {
    const {checks, size} = sizeCheck(rules, 50);
    assert.equal(size.passed, true, size.message_for_user);
    assert.equal(checks.find((c) => c.id === 'centred')!.passed, true);
    assert.ok(!checks.some((c) => !c.passed && /closer/i.test(c.message_for_user)));
  });

  test(`${name}: 35-60 % passes; "move closer" only under 30 %, "move back" only over 65 %`, () => {
    for (const pct of [30.5, 35, 40, 50, 55, 60, 64.5]) assert.equal(sizeCheck(rules, pct).size.passed, true, `${pct} %`);
    const small = sizeCheck(rules, 29).size;
    assert.equal(small.passed, false);
    assert.match(small.message_for_user, /closer/i);
    const big = sizeCheck(rules, 66).size;
    assert.equal(big.passed, false);
    assert.doesNotMatch(big.message_for_user, /closer/i);
  });
}

// Phones: the oval is sized for arm's length, as a % of the frame's LONG side (LIVE.ovalPhone).
for (const [name, rules] of [['document', passport], ['studio', studio]] as const) {
  for (const [fw, fh] of [[1080, 1920], [1920, 1080]]) {
    const long = Math.max(fw, fh);
    const phoneCheck = (pctOfLong: number) => {
      const g = guideFor(fw, fh, rules, 'selfie', true);
      const h = (pctOfLong / 100) * long;
      const chinY = g.oval.cy + h / 2;
      const eyeY = chinY - h / LIVE.headFromEyeChin;
      const s: FaceSample = {faces: 1, rightEye: {x: g.oval.cx - 0.17 * h, y: eyeY}, leftEye: {x: g.oval.cx + 0.17 * h, y: eyeY},
        chin: {x: g.oval.cx, y: chinY}, yaw: 0, pitch: 0, blink: 0, light: null};
      return {g, size: runChecks(s, [s, s, s, s, s], g, rules).find((c) => c.id === 'face_size')!};
    };

    test(`phone ${name} ${fw}x${fh}: oval fits the dashed frame, about 40 % of the long side when there is room`, () => {
      const {g} = phoneCheck(40);
      assert.ok(2 * g.oval.ry <= LIVE.ovalPhone.maxCropShare * g.crop.h + 1e-6);
      if (fh > fw) assert.ok(Math.abs((2 * g.oval.ry) / long - 0.4) < 0.02, `oval ${(2 * g.oval.ry / long).toFixed(3)}`);
    });

    test(`phone ${name} ${fw}x${fh}: arm's length passes; far away = "closer"`, () => {
      const P = LIVE.ovalPhone;
      // Only the sizes the oval can show (a landscape frame caps it): from "closer" to the cap.
      const {g} = phoneCheck(40);
      const top = Math.min(P.backAbovePct - 1, (100 * 2 * g.oval.ry) / long);
      for (const pct of [P.closerBelowPct + 1, (P.closerBelowPct + top) / 2, top]) assert.equal(phoneCheck(pct).size.passed, true, `${pct} %`);
      const far = phoneCheck(P.closerBelowPct - 2).size;
      assert.equal(far.passed, false);
      assert.match(far.message_for_user, /closer/i);
    });
  }
}

test('laptop guide unchanged by the phone sizes', () => {
  const a = guideFor(W, H, passport, 'selfie');
  const b = guideFor(W, H, passport, 'selfie', false);
  assert.deepEqual(a, b);
  assert.ok(Math.abs(2 * a.oval.ry / a.crop.h - LIVE.oval.heightPct / 100) < 1e-9);
});
