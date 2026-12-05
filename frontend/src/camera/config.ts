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
  /** Oval width / oval height (a face with hair is about 3/4 as wide as it is tall). */
  ovalWidthRatio: 0.74,
  /** Head height / the guide's head height: accepted range. Below = "move closer",
   *  above = "move back". 1.12 keeps the crop inside the frame (0.78 x 1.12 = 0.87). */
  sizeMin: 0.86,
  sizeMax: 1.12,
  /** Head centre may be this far from the oval's centre, as a share of the oval's height. */
  centreTol: 0.14,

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

  // ---- Light ------------------------------------------------------------------------------
  /** Mean brightness (luma 0-255) of the face box. Server: face_luma_min 60 / max 215. */
  faceLumaMin: 72,
  faceLumaMax: 205,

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

  // ---- Capture ----------------------------------------------------------------------------
  /** JPEG quality of the captured full-resolution frame. */
  captureJpegQuality: 0.95,
} as const;
