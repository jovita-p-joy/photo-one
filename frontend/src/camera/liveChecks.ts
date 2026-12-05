/**
 * Live checks for the camera guide: pure functions, no DOM, no MediaPipe.
 * All positions are in CAMERA-FRAME pixels (the un-mirrored video frame, y down), the same
 * coordinates the server will see in the captured photo.
 *
 * Each check returns the same shape as the server's validation results
 * ({id, passed, value, threshold, message_for_user}); the first failing one, in the order below,
 * is the single instruction shown to the customer.
 */
import {LIVE} from './config';
import type {GuideRules} from './rules';

export type Pt = {x: number; y: number};

/** Where the guide oval and the final photo's crop sit in the camera frame. */
export type Guide = {
  frameW: number;
  frameH: number;
  crop: {x: number; y: number; w: number; h: number};
  oval: {cx: number; cy: number; rx: number; ry: number};
  /** Head height (chin to top of head) the guide asks for, in frame pixels. */
  headH: number;
};

export function guideFor(frameW: number, frameH: number, rules: GuideRules): Guide {
  // The final photo (crop) as big as allowed by both the frame's height and width, centred.
  const cropH = Math.min(LIVE.cropFillIdeal * frameH, (LIVE.cropFillMaxWidth * frameW) / rules.aspect);
  const cropW = cropH * rules.aspect;
  const crop = {x: (frameW - cropW) / 2, y: (frameH - cropH) / 2, w: cropW, h: cropH};
  // The head inside it, placed the way the server crops: head = middle of the document's range,
  // free space split 42 % above the head / 58 % below the chin.
  const headH = (cropH * rules.headPct) / 100;
  const headTop = crop.y + (cropH - headH) * LIVE.headTopMarginShare;
  const oval = {cx: frameW / 2, cy: headTop + headH / 2, rx: (headH * LIVE.ovalWidthRatio) / 2, ry: headH / 2};
  return {frameW, frameH, crop, oval, headH};
}

/** What the face tracker measured in one video frame. */
export type FaceSample = {
  /** Number of faces found (0, 1 or 2+; the tracker looks for at most 2). */
  faces: number;
  /** Subject's right eye (image left) and left eye (image right), iris centres. */
  rightEye: Pt;
  leftEye: Pt;
  chin: Pt;
  /** Degrees, same conventions as the server (engine/face.py): yaw > 0 = turned to the image's
   *  right, pitch > 0 = chin up. */
  yaw: number;
  pitch: number;
  /** eyeBlink blendshape of the more-closed eye, 0-1. */
  blink: number;
  /** Mean luma (0-255) of the face box; null if it could not be sampled. */
  luma: number | null;
};

export type CheckId = 'face_count' | 'face_size' | 'centred' | 'roll' | 'yaw_pitch' | 'eyes_open' | 'brightness' | 'still';

export type Check = {
  id: CheckId;
  passed: boolean;
  value: number | null;
  threshold: number | [number, number] | null;
  message_for_user: string;
};

const mid = (a: Pt, b: Pt): Pt => ({x: (a.x + b.x) / 2, y: (a.y + b.y) / 2});
const dist = (a: Pt, b: Pt) => Math.hypot(a.x - b.x, a.y - b.y);
const round = (v: number, d = 2) => Math.round(v * 10 ** d) / 10 ** d;

/** Head height (chin to top of head) estimated like the server: 2 x eye-to-chin. */
export function headHeight(s: FaceSample): number {
  return LIVE.headFromEyeChin * dist(mid(s.rightEye, s.leftEye), s.chin);
}

/** Roll in degrees from the eye line, same formula as engine/face.py roll_from_eyes. */
export function rollFromEyes(rightEye: Pt, leftEye: Pt): number {
  return (-Math.atan2(leftEye.y - rightEye.y, leftEye.x - rightEye.x) * 180) / Math.PI;
}

/** Average movement over the recent samples (oldest first), as a share of head height. */
export function movement(history: FaceSample[]): number {
  const recent = history.slice(-LIVE.movementFrames);
  if (recent.length < 2) return 0;
  let total = 0;
  for (let i = 1; i < recent.length; i++) {
    const a = recent[i - 1];
    const b = recent[i];
    const h = headHeight(b);
    // Position of the eyes plus change of head size (moving towards / away from the camera).
    total += dist(mid(a.rightEye, a.leftEye), mid(b.rightEye, b.leftEye)) / h + Math.abs(headHeight(a) - h) / h;
  }
  return total / (recent.length - 1);
}

/**
 * Run the checks in priority order. `history` = previous samples with a face (oldest first),
 * including `s` as the last one. Stops at "no face / several faces" (nothing else can be measured).
 */
export function runChecks(s: FaceSample, history: FaceSample[], guide: Guide, rules: GuideRules): Check[] {
  if (s.faces !== 1) {
    return [
      {
        id: 'face_count',
        passed: false,
        value: s.faces,
        threshold: 1,
        message_for_user: s.faces === 0 ? 'Move your face into the oval' : 'Only one person in the picture, please',
      },
    ];
  }
  const checks: Check[] = [{id: 'face_count', passed: true, value: 1, threshold: 1, message_for_user: ''}];

  // 1. Size: head height compared with the guide's head height.
  const h = headHeight(s);
  const size = h / guide.headH;
  checks.push({
    id: 'face_size',
    passed: size >= LIVE.sizeMin && size <= LIVE.sizeMax,
    value: round(size),
    threshold: [LIVE.sizeMin, LIVE.sizeMax],
    message_for_user: size < LIVE.sizeMin ? 'Move a little closer' : 'Move back a little',
  });

  // 2. Centre: the middle of the head (between the estimated top and the chin) vs the oval's
  // centre. The preview is a MIRROR, so "left" in the message is the customer's left on screen:
  // a face right of centre in the camera frame shows LEFT of centre in the mirrored preview.
  const eyes = mid(s.rightEye, s.leftEye);
  const headCentre = {x: eyes.x, y: s.chin.y - h / 2};
  const dx = (headCentre.x - guide.oval.cx) / guide.headH;
  const dy = (headCentre.y - guide.oval.cy) / guide.headH;
  const off = Math.max(Math.abs(dx), Math.abs(dy));
  let where: string;
  if (Math.abs(dx) >= Math.abs(dy)) where = dx > 0 ? 'move right a little' : 'move left a little';
  else where = dy > 0 ? 'move up a little' : 'move down a little';
  checks.push({
    id: 'centred',
    passed: off <= LIVE.centreTol,
    value: round(off),
    threshold: LIVE.centreTol,
    message_for_user: `Centre your face — ${where}`,
  });

  // 3. Roll (head tilted to one side), from the eye line.
  const relax = rules.poseRelaxed ? LIVE.childPoseRelax : 1;
  const rollMax = (rules.editsAllowed ? LIVE.rollMaxDeg : LIVE.rollMaxNoEditDeg) * relax;
  const roll = rollFromEyes(s.rightEye, s.leftEye);
  checks.push({id: 'roll', passed: Math.abs(roll) <= rollMax, value: round(roll, 1), threshold: round(rollMax, 1), message_for_user: 'Keep your head straight'});

  // 4. Yaw / pitch (turned sideways, chin up or down).
  const yawMax = LIVE.yawMaxDeg * relax;
  const pitchMax = LIVE.pitchMaxDeg * relax;
  const yawOver = Math.abs(s.yaw) / yawMax;
  const pitchOver = Math.abs(s.pitch) / pitchMax;
  checks.push({
    id: 'yaw_pitch',
    passed: yawOver <= 1 && pitchOver <= 1,
    value: round(Math.max(yawOver, pitchOver)),
    threshold: 1,
    message_for_user: pitchOver > yawOver ? (s.pitch > 0 ? 'Lower your chin a little' : 'Raise your chin a little') : 'Look straight at the camera',
  });

  // 5. Eyes open (not required for babies on most documents).
  if (rules.eyesOpenRequired) {
    checks.push({id: 'eyes_open', passed: s.blink < LIVE.blinkMax, value: round(s.blink), threshold: LIVE.blinkMax, message_for_user: 'Open your eyes'});
  }

  // 6. Light on the face.
  if (s.luma != null) {
    checks.push({
      id: 'brightness',
      passed: s.luma >= LIVE.faceLumaMin && s.luma <= LIVE.faceLumaMax,
      value: Math.round(s.luma),
      threshold: [LIVE.faceLumaMin, LIVE.faceLumaMax],
      message_for_user: s.luma < LIVE.faceLumaMin ? 'More light — face a window or a lamp' : 'Too bright — move out of direct light',
    });
  }

  // 7. Holding still.
  const move = movement(history);
  checks.push({id: 'still', passed: move <= LIVE.movementMax, value: round(move, 3), threshold: LIVE.movementMax, message_for_user: 'Hold still'});

  return checks;
}

/** The single instruction to show: the first failing check, or null when all pass. */
export function firstProblem(checks: Check[]): Check | null {
  return checks.find((c) => !c.passed) ?? null;
}
