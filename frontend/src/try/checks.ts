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
import {guideFor, runChecks, type Check, type CheckId, type FaceSample} from '../camera/liveChecks';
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
  eyes_open: 'Eyes open',
  roll: 'Head straight',
  yaw_pitch: 'Looking at the camera',
  brightness: 'Light on the face',
  even_light: 'Even light',
  backlight: 'No light behind',
};

export function stillChecks(sample: FaceSample, imgW: number, imgH: number, rules: GuideRules): Check[] {
  const guide = guideFor(imgW, imgH, rules, 'selfie');
  // Movement needs a history; a single photo has none, and the size/centring checks are about
  // the camera frame (the demo frames the photo itself), so only the KEEP checks are used.
  return runChecks(sample, [sample], guide, rules)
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
}

/** The checks that stop the downloads (the photo must be taken again). */
export const blocking = (checks: Check[]) => checks.filter((c) => !c.passed && c.level === 'fail');
