/**
 * Every number the live camera guide uses, in one place, so they can be tuned on real phones.
 * Where a value has a server-side twin it is named; the live values are a little STRICTER than
 * the server's (backend/engine/config.py QUALITY), so a photo that turns green here also passes
 * the server's checks.
 */
export const LIVE = {
  // ---- Detection loop --------------------------------------------------------------------
  /** Minimum time between two face detections: 66 ms = about 15 per second. */
  detectIntervalMs: 66,

  // ---- Head size and position --------------------------------------------------------------
  /** Head height (chin to top of head) = HEAD_FROM_EYE_CHIN x eye-to-chin distance.
   *  Same estimate as the server: crown = eyes + CROWN_K (1.0) x eye-to-chin, so 2.0 in total. */
  headFromEyeChin: 2.0,
  /** The guide places the document's crop (its final photo) so it fills this share of the camera
   *  frame's height: room around it for the server to crop, but enough pixels for print. */
  cropFillIdeal: 0.78,
  /** ...and at most this share of the frame's width (narrow portrait frames). */
  cropFillMaxWidth: 0.9,
  /** Where the head sits inside the crop: share of the free space ABOVE the head
   *  (server: HEAD_TOP_MARGIN_SHARE = 0.42). */
  headTopMarginShare: 0.42,
  /** The final photo's frame may grow to at most this share of the camera frame (a head that
   *  is bigger than that cannot be cropped without cutting the top or the chin off). */
  cropFillMax: 0.95,
  /** Oval width / oval height (a face with hair is about 3/4 as wide as it is tall). */
  ovalWidthRatio: 0.74,
  /** Head centre may be this far from the oval's centre, as a share of the oval's height. */
  centreTol: 0.14,

  // ---- The oval and the distance check (selfie mode, and studio mode) ----------------------
  // All four are % of the DASHED FRAME's height (the final photo's frame on screen); the head
  // is measured from hair top to chin. A person sitting at a normal laptop distance, shoulders
  // and chest in view, has the head at about 50 % of it, and that passes.
  oval: {
    /** Oval height: a head-sized oval. */
    heightPct: 55,
    /** Oval centre, from the top of the dashed frame (50 = middle; 45 = slightly above). */
    centrePct: 45,
    /** "Move a little closer" only when the head is under this. */
    closerBelowPct: 30,
    /** "Move back" only when the head is over this (studio: or the hair / chin is cut off). */
    backAbovePct: 65,
  },
  /** Phones (selfie and studio): the oval is sized for the phone held at ARM'S LENGTH, as a %
   *  of the camera frame's LONG side (portrait or landscape: the same distance gives the same
   *  value). The laptop sizes above would make a phone user step far back. Front cameras are
   *  about 26 mm equivalent: at 50-60 cm the head (hair to chin) is about 40 % of the long side. */
  ovalPhone: {
    headLongSidePct: 40,
    /** "Move a little closer" under this, "move back" over this (same scale). */
    closerBelowPct: 27,
    backAbovePct: 56,
    /** The oval never takes more than this share of the dashed frame's height. */
    maxCropShare: 0.85,
  },

  // ---- Demo studio mode (the API's document has `studio` set) ------------------------------
  // The server frames a studio portrait (3:4, head and chest). The guide frame (3:4) is as tall
  // as the camera frame allows; the oval and the distance limits are LIVE.oval above. Also
  // "move back" when the hair or chin is cut off by the camera frame's edge.
  studio: {
    /** The 3:4 frame fills this share of the camera frame's height (less on a narrow frame). */
    cropFill: 0.95,
    /** Head top (hair) may come this close to the camera frame's top edge, chin this close to
     *  its bottom edge, as a share of the head height, before it counts as cut off. */
    edgeMargin: 0.04,
    /** Left / right only, as a share of the head height: the server centres the crop itself. */
    centreTol: 0.35,
  },

  // ---- Studio preview (live background replacement in the camera view) ---------------------
  // MediaPipe ImageSegmenter (selfie_segmenter, 256x256) on a small copy of the video; the
  // mask is scaled up over the full-size preview, which gives it its soft edge.
  segment: {
    /** Width of the copy the mask is made from: laptop / phone (lower = faster). */
    widthDesktop: 256,
    widthPhone: 160,
    /** Mask confidence mapped through smoothstep(lo, hi): below lo = background, above hi =
     *  person, a soft ramp between (the soft edge). */
    edgeLo: 0.35,
    edgeHi: 0.75,
    /** Weight of the newest mask against the previous ones (less = steadier, slower edge). */
    temporal: 0.6,
    /** Longest side the preview is drawn at (the screen rarely shows more). */
    drawLongSide: 1280,
    drawLongSidePhone: 720,
    /** At most one segmentation per this many ms (about 15 a second, like the face tracker). */
    minIntervalMs: 66,
    /** ...and at most this share of the main thread's time: a phone that takes 60 ms per mask
     *  segments every 200 ms (the person's edge then lags a little, the video stays smooth). */
    busyShare: 0.3,
  },
  /** Darkening outside the photo's frame (0-1), so the frame looks like the final photo. */
  outsideDim: 0.58,

  // ---- Pose (degrees) ---------------------------------------------------------------------
  /** Head tilt (roll) from the eye line. Server fails above 4 deg when edits are not allowed;
   *  otherwise it straightens up to 15 deg, but straight is still better. */
  rollMaxDeg: 6,
  rollMaxNoEditDeg: 3.5,
  /** Turned sideways / chin up-down. Server: yaw_max_deg 8, pitch_max_deg 10. */
  yawMaxDeg: 6,
  pitchMaxDeg: 8,
  /** Multiplier for the pose limits when the document relaxes pose/gaze for the subject's age
   *  (rule children.under_1 / under_10: pose_relaxed, gaze_relaxed). */
  childPoseRelax: 1.6,

  // ---- Eyes -------------------------------------------------------------------------------
  /** MediaPipe eyeBlink blendshape (0-1), the more-closed eye counts. Server: blink_fail 0.60. */
  blinkMax: 0.5,

  // ---- "Someone else takes it" (helper) mode -------------------------------------------------
  // The helper stands about 1.5 m away with the BACK camera: a longer distance flattens the
  // face the way a studio camera does (at arm's length the nose looks bigger), and the back
  // camera is sharper. The face is then small in the frame, so the guide is sized for the
  // distance instead of filling the frame.
  helper: {
    /** Camera to face distance the guide is sized for. */
    distanceCm: 150,
    /** Adult chin-to-top-of-head height (the guide's head height estimate is 2 x eye-to-chin). */
    headHeightCm: 23,
    /** Focal length in pixels / the frame's long side. A phone's main camera is about 26 mm
     *  (35 mm equivalent): 26 / 34.6 (the 4:3 frame's long side in that format) = 0.75. */
    focalPerLongSide: 0.75,
    /** Accepted head size / the guide's: 0.72-1.45 = roughly 1.05 m to 2.1 m away. */
    sizeMin: 0.72,
    sizeMax: 1.45,
    /** Ask the back camera for its full 4:3 sensor (12 MP). "ideal": a camera that can't do it
     *  gives its closest size, it never fails. */
    idealLongSide: 4096,
    idealShortSide: 3072,
    /** The preview (not the photo) is zoomed in so the final photo's frame fills about this
     *  share of the screen's height, but never more than previewZoomMax x. */
    previewCropFill: 0.7,
    previewZoomMax: 2.5,
  },

  // ---- Resolution (both modes) ----------------------------------------------------------------
  /** The head must have enough camera pixels that the most-enlarged output is enlarged at
   *  most this much. Server: upscale_warn 2.0 / upscale_fail 3.0. (A 600 dpi print needs a lot:
   *  for some documents the helper guide then asks for a little less than 1.5 m.) */
  maxUpscale: 1.8,

  // ---- Light ------------------------------------------------------------------------------
  /** Mean brightness (luma 0-255) of the face box. Server: face_luma_min 60 / max 215.
   *  Stricter than before (72 / 205): a face that is only just bright enough looks flat and
   *  noisy in print. */
  faceLumaMin: 80,
  faceLumaMax: 200,
  /** Even light: darker half / brighter half of the face (left vs right, mean luma).
   *  Server: light_ratio_warn 0.60 / fail 0.45 (ordinary room light measured 0.67-0.84).
   *  Below evenFail: blocks the photo. Below evenWarn: a hint only, the photo is still taken. */
  evenFail: 0.6,
  evenWarn: 0.65,
  /** Bright light behind the person (window, lamp): share of the background beside and above
   *  the head that is clipped (luma >= backlightClipLuma) AND the face this much darker than
   *  that background. Only a hint on its own (a white wall can clip too); when the face is
   *  also too dark it becomes the reason given for "too dark". */
  backlightClipLuma: 240,
  backlightClipShare: 0.15,
  backlightDiff: 70,
  /** How many detections in a row a hint must be seen before it shows (~0.5 s) and how many
   *  clean ones before it hides again (~1 s): light hints must not flicker. */
  hintShowFrames: 8,
  hintHideFrames: 15,

  // ---- Movement ---------------------------------------------------------------------------
  /** Average movement between detections, as a share of the head height (position + size). */
  movementMax: 0.022,
  /** How many recent detections the movement is averaged over. */
  movementFrames: 4,

  // ---- Timing and stability ---------------------------------------------------------------
  /** A new instruction is shown only after it was the top problem in this many detections in a
   *  row (stops the message flickering between two problems). */
  confirmFrames: 2,
  /** During the countdown a problem must last this many detections (~330 ms) to cancel it,
   *  so a single blink does not restart everything. */
  countdownCancelFrames: 5,
  /** All checks green for this long before the countdown starts. */
  greenHoldMs: 1000,
  /** Each step of the 3-2-1 countdown. */
  countdownStepMs: 650,
  /** At the end of the countdown the latest detection must be all green; wait at most this long
   *  for one (e.g. the person blinked), then give up and start again. */
  captureWaitMs: 1200,
  /** Screen readers hear an instruction only once it has been shown this long. */
  announceDelayMs: 900,

  // ---- A still photo (phone camera app or upload), checked right after it is taken --------
  still: {
    /** Head (hair to chin, estimated) under this % of the photo's LONG side: taken from far
     *  away (a hint: the photo is still used, but it will be less sharp). Arm's length is
     *  about 40 %; a laptop webcam at a normal distance about 20-25 %. */
    farBelowLongSidePct: 15,
    /** The estimated top of the head may be this share of the head height above the photo's
     *  top edge before the head counts as cut off (the estimate is not exact). */
    cutOffTolerance: 0.1,
  },

  // ---- Capture ----------------------------------------------------------------------------
  /** JPEG quality of the captured full-resolution frame. */
  captureJpegQuality: 0.95,
} as const;
