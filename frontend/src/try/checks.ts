/**
 * Basic checks of the still photo, with the same measurements and thresholds as the live
 * camera guide (liveChecks.ts runChecks, values in camera/config.ts), so a photo the camera
 * accepted also passes here. Results are structured (CLAUDE.md rule 5): {id, passed, value,
 * threshold, message_for_user, level}. The wording is for a photo already taken ("your eyes
 * look closed"), not a live instruction.
 *
 * Blocking ("fail"): one face, eyes open, head straight. The light checks are advice
 * ("warn"): the finish already corrects small exposure problems.
 */
import {LIVE} from '../camera/config';
import {guideFor, headHeight, runChecks, type Check, type CheckId, type FaceSample} from '../camera/liveChecks';
import type {GuideRules} from '../camera/rules';

const KEEP: Partial<Record<CheckId, {fail: string; level: 'fail' | 'warn'}>> = {
  face_count: {fail: '', level: 'fail'}, // message set below (none vs several)
  eyes_open: {fail: 'Your eyes look closed — take it again with eyes open.', level: 'fail'},
  roll: {fail: 'Your head is tilted — keep it straight and level.', level: 'fail'},
  yaw_pitch: {fail: 'Look straight into the camera, chin level.', level: 'fail'},
  brightness: {fail: 'The light on your face is off — face a window for even daylight.', level: 'warn'},
  even_light: {fail: 'One side of your face is in shadow — face the light straight on.', level: 'warn'},
  backlight: {fail: 'Bright light behind you — turn so the window is in front of you.', level: 'warn'},
};

/** Friendly name of each check, for the result list. */
export const CHECK_LABEL: Partial<Record<CheckId, string>> = {
  face_count: 'One face',
  face_size: 'Whole head, close enough',
  eyes_open: 'Eyes open',
  roll: 'Head straight',
  yaw_pitch: 'Looking at the camera',
  brightness: 'Light on the face',
  even_light: 'Even light',
  backlight: 'No light behind',
};

export function stillChecks(sample: FaceSample, imgW: number, imgH: number, rules: GuideRules): Check[] {
  const guide = guideFor(imgW, imgH, rules, 'selfie');
  // Movement needs a history; a single photo has none, and the live size/centring checks are
  // about the camera's oval (the photo is framed afterwards), so only the KEEP checks are
  // used, plus framingCheck below.
  const checks = runChecks(sample, [sample], guide, rules)
    .filter((c) => c.id in KEEP)
    .map((c) => {
      const k = KEEP[c.id]!;
      const message =
        c.id === 'face_count'
          ? sample.faces === 0
            ? 'No face found — make sure your whole face is in the photo and well lit.'
            : 'More than one face — only one person in the photo, please.'
          : k.fail;
      return {...c, level: c.level === 'warn' ? 'warn' : k.level, message_for_user: c.passed ? '' : message};
    });
  if (sample.faces === 1) checks.splice(1, 0, framingCheck(sample, imgW, imgH));
  return checks;
}

/**
 * Is the whole head in the photo, and was it taken close enough? Head = hair top to chin,
 * estimated like the live guide (LIVE.headFromEyeChin x eyes-to-chin).
 * - Top of the head or the chin outside the photo: blocking (no document photo can be made).
 * - Head small for the photo (from far away): a hint only (LIVE.still).
 */
export function framingCheck(sample: FaceSample, imgW: number, imgH: number): Check & {level: 'fail' | 'warn'} {
  const h = headHeight(sample);
  const top = sample.chin.y - h;
  const cut = top < -LIVE.still.cutOffTolerance * h || sample.chin.y > imgH;
  const pct = (100 * h) / Math.max(imgW, imgH);
  const far = pct < LIVE.still.farBelowLongSidePct;
  return {
    id: 'face_size',
    passed: !cut && !far,
    value: Math.round(pct),
    threshold: LIVE.still.farBelowLongSidePct,
    message_for_user: cut
      ? 'Part of your head is cut off — hold the camera a little further away so your whole head and shoulders show.'
      : far
        ? "Taken from quite far away — hold the phone at arm's length for a sharper photo."
        : '',
    level: cut ? 'fail' : 'warn',
  };
}

/** The checks that stop the downloads (the photo must be taken again). */
export const blocking = (checks: Check[]) => checks.filter((c) => !c.passed && c.level === 'fail');
