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

/** selfie: front camera, the customer reads the screen. helper: someone else holds the phone
 *  with the back camera about 1.5 m away and reads the screen (messages are written to them). */
export type CaptureMode = 'selfie' | 'helper';

/** How the preview is shown: who reads it and whether it is mirrored (front camera). */
export type View = {mode: CaptureMode; mirrored: boolean; phone?: boolean};

/** Where the guide oval and the final photo's crop sit in the camera frame. */
export type Guide = {
  frameW: number;
  frameH: number;
  crop: {x: number; y: number; w: number; h: number};
  oval: {cx: number; cy: number; rx: number; ry: number};
  /** Head height (chin to top of head) the guide asks for, in frame pixels. */
  headH: number;
  /** Accepted head height / headH. */
  sizeRange: [number, number];
  /** Fewest head-height pixels that still give a sharp enough final photo. */
  minHeadPx: number;
  /** How much the PREVIEW is zoomed in around the frame's centre (1 = not). The captured photo
   *  is always the whole frame. */
  previewZoom: number;
};

/** The accepted head size, as a multiple of the oval's height (runChecks: size = head / oval):
 *  LIVE.oval's "move closer" and "move back" limits over its height. */
function ovalSizeRange(): [number, number] {
  const {heightPct, closerBelowPct, backAbovePct} = LIVE.oval;
  return [closerBelowPct / heightPct, backAbovePct / heightPct];
}

/** `phone`: size the oval for a phone at arm's length (LIVE.ovalPhone) instead of a laptop. */
export function guideFor(frameW: number, frameH: number, rules: GuideRules, mode: CaptureMode = 'selfie', phone = false): Guide {
  // Demo studio mode: the server frames a studio portrait (smaller head, shoulders visible), so
  // the guide is sized for that instead of the document's head size.
  const studio = rules.studio;
  const headPct = studio ? studio.headPct : rules.headPct;
  // Head pixels the most-enlarged output needs (its head at the head % the server aims at).
  const minHeadPx = (rules.outputHeightPx * headPct) / 100 / LIVE.maxUpscale;
  // The largest crop that fits the frame, by height and by width.
  const cropMax = Math.min(LIVE.cropFillMax * frameH, (LIVE.cropFillMax * frameW) / rules.aspect);

  let cropH: number;
  let sizeRange: [number, number];
  if (studio) {
    // Studio (selfie or helper alike): the 3:4 frame as tall as the camera frame allows.
    // Size limits: LIVE.oval (% of the dashed frame).
    cropH = Math.min(LIVE.studio.cropFill * frameH, (LIVE.cropFillMaxWidth * frameW) / rules.aspect);
    sizeRange = ovalSizeRange();
  } else if (mode === 'helper') {
    // Size the guide for a head seen from about 1.5 m: head px = focal px x head cm / distance cm.
    const focalPx = LIVE.helper.focalPerLongSide * Math.max(frameW, frameH);
    const atDistance = (focalPx * LIVE.helper.headHeightCm) / LIVE.helper.distanceCm;
    // ...but never smaller than the pixels the photo needs (a low-resolution camera then asks
    // the helper to come closer), and never bigger than the frame allows.
    const headPx = Math.max(atDistance, minHeadPx);
    cropH = Math.min(headPx / (headPct / 100), cropMax);
    // A bigger head than cropMax allows would push the crop out of the frame.
    sizeRange = [LIVE.helper.sizeMin, Math.max(LIVE.helper.sizeMin, Math.min(LIVE.helper.sizeMax, cropMax / cropH))];
  } else {
    // Selfie: the crop fills most of the frame; size limits: LIVE.oval.
    cropH = Math.min(LIVE.cropFillIdeal * frameH, (LIVE.cropFillMaxWidth * frameW) / rules.aspect);
    sizeRange = ovalSizeRange();
  }

  // The frame has exactly the final photo's shape (width / height of the output).
  const cropW = cropH * rules.aspect;
  const crop = {x: (frameW - cropW) / 2, y: (frameH - cropH) / 2, w: cropW, h: cropH};
  // The head inside it, placed the way the server crops. Document: head = middle of the range,
  // free space split 42 % above the head / 58 % below the chin. Studio: a fixed space above the
  // hair (top_margin_pct), the rest (shoulders) below the chin.
  // Selfie and studio: a head-sized oval (LIVE.oval, % of the dashed frame), slightly above
  // the middle. Helper (document): the head the server crops to, placed the way it crops
  // (free space split 42 % above the head / 58 % below the chin).
  const fixedOval = studio || mode !== 'helper';
  let headH = fixedOval ? (cropH * LIVE.oval.heightPct) / 100 : (cropH * headPct) / 100;
  if (fixedOval && phone) {
    // Phone: the oval (and the accepted sizes) come from the frame's long side, so the person
    // stays at arm's length; capped so the oval still fits inside the dashed frame.
    const P = LIVE.ovalPhone;
    const long = Math.max(frameW, frameH);
    headH = Math.min((long * P.headLongSidePct) / 100, P.maxCropShare * cropH);
    sizeRange = [(long * P.closerBelowPct) / 100 / headH, Math.max(1, (long * P.backAbovePct) / 100 / headH)];
  }
  const cy = fixedOval ? crop.y + (cropH * LIVE.oval.centrePct) / 100 : crop.y + (cropH - headH) * LIVE.headTopMarginShare + headH / 2;
  const oval = {cx: frameW / 2, cy, rx: (headH * LIVE.ovalWidthRatio) / 2, ry: headH / 2};

  // Helper mode: the face is small in the frame, so zoom the preview until the crop fills
  // about 70 % of the screen's height (and stays inside its width).
  const previewZoom =
    mode === 'helper' && !studio ? Math.max(1, Math.min(LIVE.helper.previewZoomMax, (LIVE.helper.previewCropFill * frameH) / cropH, (0.9 * frameW) / cropW)) : 1;
  return {frameW, frameH, crop, oval, headH, sizeRange, minHeadPx, previewZoom};
}

/** Light around and on the face, sampled from the same frame. */
export type LightSample = {
  /** Mean luma (0-255) of the inner face. */
  face: number;
  /** Mean luma of the image-left and image-right halves of the inner face. */
  faceLeft: number;
  faceRight: number;
  /** Background beside and above the head: mean luma and share of clipped (near-white) pixels. */
  bg: number;
  bgClipped: number;
};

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
  /** Light measurements; null if they could not be sampled. */
  light: LightSample | null;
};

export type CheckId =
  | 'face_count'
  | 'face_size'
  | 'resolution'
  | 'centred'
  | 'roll'
  | 'yaw_pitch'
  | 'eyes_open'
  | 'brightness'
  | 'even_light'
  | 'backlight'
  | 'still';

export type Check = {
  id: CheckId;
  passed: boolean;
  value: number | null;
  threshold: number | [number, number] | null;
  message_for_user: string;
  /** 'warn' = shown as a hint, but the photo is still taken (like the server's warnings).
   *  Missing = 'fail': the photo waits until it passes. */
  level?: 'fail' | 'warn';
};

/**
 * Every instruction, per mode. Selfie: spoken to the person in the photo. Helper: spoken to the
 * person holding the phone, who can move the phone or ask the other person to move.
 */
const MSG = {
  selfie: {
    noFace: 'Move your face into the oval',
    manyFaces: 'Only one person in the picture, please',
    closer: 'Move a little closer',
    back: 'Move back a little',
    sharper: 'Move a little closer — your face is too small for a sharp photo',
    sharperHint: 'For best quality, move a little closer',
    left: 'Centre your face — move left a little',
    right: 'Centre your face — move right a little',
    up: 'Centre your face — move up a little',
    down: 'Centre your face — move down a little',
    roll: 'Keep your head straight',
    chinDown: 'Lower your chin a little',
    chinUp: 'Raise your chin a little',
    look: 'Look straight at the camera',
    eyes: 'Open your eyes',
    dark: 'More light — face a window',
    bright: 'Too bright — move out of direct sunlight',
    backlit: 'Bright light behind you — turn around to face the window',
    backlitHint: 'Window or lamp behind you? Turn to face it instead',
    uneven: 'One side of your face is in shadow — face the window straight on',
    unevenHint: 'Light is a little uneven — face the window straight on',
    still: 'Hold still',
  },
  helper: {
    noFace: "Point the camera at the person's face",
    manyFaces: 'Only one person in the picture, please',
    closer: 'Step a little closer',
    back: 'Step back a little — about 1.5 m away',
    sharper: 'Step a little closer — the face is too small for a sharp photo',
    sharperHint: 'For best quality, step a little closer',
    left: 'Move the phone a little to the left',
    right: 'Move the phone a little to the right',
    up: 'Raise the phone a little',
    down: 'Lower the phone a little',
    roll: 'Hold the phone level — head straight',
    // Chin up/down also happens when the phone is above or below their eyes.
    chinDown: 'Chin down a little — phone at eye level',
    chinUp: 'Chin up a little — phone at eye level',
    look: 'Ask them to look straight at the camera',
    eyes: 'Eyes open, please',
    dark: 'More light — turn them to face a window',
    bright: 'Too bright — move out of direct sunlight',
    backlit: 'Bright light behind them — turn them to face the window',
    backlitHint: 'Window or lamp behind them? Turn them to face it instead',
    uneven: 'One side of the face is in shadow — turn them to face the window',
    unevenHint: 'Light is a little uneven — turn them to face the window',
    still: 'Hold the phone steady',
  },
} as const;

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

/** Darker half / brighter half of the face: 1 = even light. */
export function evenRatio(l: LightSample): number {
  const hi = Math.max(l.faceLeft, l.faceRight);
  return hi > 0 ? Math.min(l.faceLeft, l.faceRight) / hi : 1;
}

/** A bright light behind the person: much of the background is clipped and the face is a lot
 *  darker than it. (A clipped white wall alone can look the same, so this is only a hint unless
 *  the face is also too dark.) */
export function isBacklit(l: LightSample): boolean {
  return l.bgClipped >= LIVE.backlightClipShare && l.bg - l.face >= LIVE.backlightDiff;
}

/**
 * Run the checks in priority order. `history` = previous samples with a face (oldest first),
 * including `s` as the last one. Stops at "no face / several faces" (nothing else can be measured).
 */
export function runChecks(s: FaceSample, history: FaceSample[], guide: Guide, rules: GuideRules, view: View = {mode: 'selfie', mirrored: true}): Check[] {
  const msg = MSG[view.mode];
  if (s.faces !== 1) {
    return [{id: 'face_count', passed: false, value: s.faces, threshold: 1, message_for_user: s.faces === 0 ? msg.noFace : msg.manyFaces}];
  }
  const checks: Check[] = [{id: 'face_count', passed: true, value: 1, threshold: 1, message_for_user: ''}];

  // 1. Size: head height compared with the guide's head height.
  const h = headHeight(s);
  const size = h / guide.headH;
  const [sizeMin, sizeMax] = guide.sizeRange;
  // Studio: also "move back" when the hair top or the chin is (nearly) out of the camera frame.
  const edge = LIVE.studio.edgeMargin * h;
  const cutOff = Boolean(rules.studio) && (s.chin.y - h < edge || s.chin.y > guide.frameH - edge);
  checks.push({
    id: 'face_size',
    passed: size >= sizeMin && size <= sizeMax && !cutOff,
    value: round(size),
    threshold: [round(sizeMin), round(sizeMax)],
    message_for_user: size < sizeMin && !cutOff ? msg.closer : msg.back,
  });

  // 1b. Enough pixels on the head for the final photo (matters when the camera gives a small
  // frame, e.g. a laptop webcam, or the helper stands far away). Demo studio mode: a hint
  // only, the photo is still taken (it is a demo look, not a document that must print sharp),
  // and not shown at an accepted distance: the guide must never say "move closer" to someone
  // at the right distance (closer would also cut off the chest).
  const sizeOk = size >= sizeMin && size <= sizeMax;
  const lowRes = h < guide.minHeadPx && !(rules.studio && sizeOk);
  checks.push({
    id: 'resolution',
    passed: !lowRes,
    value: Math.round(h),
    threshold: Math.round(guide.minHeadPx),
    message_for_user: rules.studio ? msg.sharperHint : msg.sharper,
    ...(rules.studio ? {level: 'warn' as const} : {}),
  });

  // 2. Centre: the middle of the head (between the estimated top and the chin) vs the oval's
  // centre. dx, dy are in the camera frame; on a mirrored preview (front camera) left and right
  // are swapped on screen.
  const eyes = mid(s.rightEye, s.leftEye);
  const headCentre = {x: eyes.x, y: s.chin.y - h / 2};
  const dx = (headCentre.x - guide.oval.cx) / guide.headH;
  // Studio: left / right only, and lenient (the server places the head in the frame itself;
  // up / down is covered by the cut-off check above).
  const dy = rules.studio ? 0 : (headCentre.y - guide.oval.cy) / guide.headH;
  const off = Math.max(Math.abs(dx), Math.abs(dy));
  const centreTol = rules.studio ? LIVE.studio.centreTol : LIVE.centreTol;
  const onScreenRight = view.mirrored ? dx < 0 : dx > 0; // face shown right of the oval
  let where: string;
  if (Math.abs(dx) >= Math.abs(dy)) {
    // Selfie: the person moves themselves back into the oval (face shown right -> "move left").
    // Helper: the phone follows the face (face shown right -> move the phone right).
    if (view.mode === 'helper') where = onScreenRight ? msg.right : msg.left;
    else where = onScreenRight ? msg.left : msg.right;
  } else if (view.mode === 'helper') where = dy > 0 ? msg.down : msg.up; // face low -> aim lower
  else where = dy > 0 ? msg.up : msg.down;
  checks.push({id: 'centred', passed: off <= centreTol, value: round(off), threshold: centreTol, message_for_user: where});

  // 3. Roll (head tilted to one side, or the phone held crooked), from the eye line.
  const relax = rules.poseRelaxed ? LIVE.childPoseRelax : 1;
  const rollMax = (rules.editsAllowed ? LIVE.rollMaxDeg : LIVE.rollMaxNoEditDeg) * relax;
  const roll = rollFromEyes(s.rightEye, s.leftEye);
  checks.push({id: 'roll', passed: Math.abs(roll) <= rollMax, value: round(roll, 1), threshold: round(rollMax, 1), message_for_user: msg.roll});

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
    message_for_user: pitchOver > yawOver ? (s.pitch > 0 ? msg.chinDown : msg.chinUp) : msg.look,
  });

  // 5. Eyes open (not required for babies on most documents).
  if (rules.eyesOpenRequired) {
    checks.push({id: 'eyes_open', passed: s.blink < LIVE.blinkMax, value: round(s.blink), threshold: LIVE.blinkMax, message_for_user: msg.eyes});
  }

  // 6. Light.
  const l = s.light;
  if (l) {
    const backlit = isBacklit(l);
    // 6a. Brightness of the face. Too dark with a bright background behind = backlight: say so,
    // it is the cause and "more light" would not fix it.
    checks.push({
      id: 'brightness',
      passed: l.face >= LIVE.faceLumaMin && l.face <= LIVE.faceLumaMax,
      value: Math.round(l.face),
      threshold: [LIVE.faceLumaMin, LIVE.faceLumaMax],
      message_for_user: l.face < LIVE.faceLumaMin ? (backlit ? msg.backlit : msg.dark) : msg.bright,
    });
    // 6b. Even light: one side of the face in shadow (light from the side). Blocks below
    // evenFail, a hint below evenWarn.
    const ratio = evenRatio(l);
    checks.push({
      id: 'even_light',
      passed: ratio >= LIVE.evenWarn,
      value: round(ratio),
      threshold: [LIVE.evenFail, LIVE.evenWarn],
      message_for_user: ratio < LIVE.evenFail ? msg.uneven : msg.unevenHint,
      level: ratio < LIVE.evenFail ? 'fail' : 'warn',
    });
    // 6c. Bright light behind the person (hint only, see isBacklit).
    checks.push({
      id: 'backlight',
      passed: !backlit,
      value: round(l.bgClipped),
      threshold: LIVE.backlightClipShare,
      message_for_user: msg.backlitHint,
      level: 'warn',
    });
  }

  // 7. Holding still.
  const move = movement(history);
  checks.push({id: 'still', passed: move <= LIVE.movementMax, value: round(move, 3), threshold: LIVE.movementMax, message_for_user: msg.still});

  return checks;
}

/** The single instruction to show: the first failing check that blocks, or null when none. */
export function firstProblem(checks: Check[]): Check | null {
  return checks.find((c) => !c.passed && c.level !== 'warn') ?? null;
}

/** The first failing warning-level check: shown as a hint, the photo is still taken. */
export function firstHint(checks: Check[]): Check | null {
  return checks.find((c) => !c.passed && c.level === 'warn') ?? null;
}

/** The instruction shown before the first detection. */
export const idleMessage = (mode: CaptureMode) => MSG[mode].noFace;
