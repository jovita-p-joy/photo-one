/**
 * Every number of the browser-only demo (/try) in one place (CLAUDE.md rule 7).
 * The studio numbers mirror backend/engine/config.py STUDIO_* so the demo frames like the
 * server's demo studio mode; change both together.
 */
export const TRY = {
  /** Same as engine/config.py STUDIO_* (the API sends these as the document's `studio` block). */
  studio: {
    headPct: 45, // STUDIO_HEAD_PCT
    cameraHeadPct: 40, // STUDIO_CAMERA_HEAD_PCT: the camera oval
    topMarginPct: 8, // STUDIO_TOP_MARGIN_PCT: space above the hair, % of the photo height
    closerBelowPct: 20, // STUDIO_CAMERA_CLOSER_PCT
    backAbovePct: 50, // STUDIO_CAMERA_BACK_PCT
    roomHeadPct: 45, // STUDIO_CAMERA_ROOM_PCT
    aspect: [3, 4] as [number, number], // STUDIO_ASPECT
    background: '#FFFFFF', // STUDIO_BACKGROUND
  },

  /** Framing of the finished photo (src/try/framing.ts). Head = top of hair to chin, as % of
   *  the photo height. */
  framing: {
    /** Below this the photo was taken from far away: zoom in ... */
    zoomBelowPct: 40,
    /** ... to this head size ... */
    zoomTargetPct: 42,
    /** ... but keep at least this many source pixels in the crop's height (the digital photo is
     *  1800 px high, so at most 2x upscaling); stopped early = "move closer" hint. */
    minCropHeightPx: 900,
    /** Above this the person was too close: no zoom out (nothing to show below the photo),
     *  white padding at the top and sides only, and a "move back" hint. */
    backAbovePct: 45,
  },

  /** Photos are processed at full resolution. Only the FACE DETECTION gets a copy with at most
   *  this long side (its model works at 256 px; a 24 MP texture can exceed a phone GPU's limit). */
  detectMaxSidePx: 2048,

  /** The files: same sizes as engine/config.py STUDIO_OUTPUTS. */
  digital: {width: 1350, height: 1800, jpegQuality: 0.95},
  print: {widthMm: 30, heightMm: 40},

  /** 4 x 6 inch print sheet, same layout numbers as engine/config.py SHEET_*. */
  sheet: {
    widthIn: 6,
    heightIn: 4,
    dpi: 300,
    marginPx: 30,
    gapPx: 24,
    textStripPx: 36,
    textSizePx: 22,
    textColour: 'rgb(120,120,120)',
    cutMarkPx: 14,
    cutMarkColour: 'rgb(160,160,160)',
    jpegQuality: 0.95,
  },

  /** Cut-out (src/try/matte.ts). */
  matte: {
    /** MODNet input: the region is drawn with about this short side (MODNet's reference size;
     *  both sides are then rounded to multiples of 32). */
    modnetShortSide: 512,
    /** MODNet gate (matte.ts gateMatte): the selfie model's person confidence ramped lo -> hi,
     *  widened and softened by these shares of the mask height. 1 % / 0.5 % removed a sofa
     *  touching the shoulders without cutting into the hair; 2-3 % left a blurred patch. */
    gateLo: 0.3,
    gateHi: 0.7,
    gateDilateShare: 0.01,
    gateSoftenShare: 0.005,
    /** The region given to the segmenter is the framed box plus this share on each side. */
    regionPadShare: 0.08,
    /** MediaPipe fallback: its input is drawn at most this big (the models work at 256 px). */
    segInputPx: 512,
    /** Guided filter (edge refinement of the mask, computed at the full output resolution):
     *  radius as a share of the photo height, and the regularisation (smaller = follows the
     *  photo's edges more closely). */
    guidedRadiusShare: 0.006,
    guidedEps: 0.0008,
    /** Slight contrast curve on alpha: below lo = background, above hi = person. */
    alphaLo: 0.08,
    alphaHi: 0.92,
    /** Edge-colour clean-up: blur radius (share of photo height) for the nearby person colour. */
    decontamRadiusShare: 0.012,
    /** Person confidence counted as "person" when looking for the top of the hair. */
    hairTopConf: 0.5,
  },

  /** Light finish (src/try/finish.ts): person only, small, capped corrections. */
  finish: {
    /** White balance only from a light, nearly grey wall (its cast is the light's cast). */
    wbWallMinLuma: 120,
    wbWallMaxChroma: 0.12,
    wbMaxGain: 0.08,
    /** Exposure: face luma (0-255) moved towards this, gain capped. */
    faceLumaTarget: 150,
    faceLumaLow: 125,
    faceLumaHigh: 200,
    exposureMaxGain: 1.3,
    exposureMinGain: 0.85,
    /** Contrast: colours this much further from the person's mean (engine STUDIO_CONTRAST). */
    contrast: 0.08,
    /** Unsharp mask on the person: amount (0 = off); radius 1 px. */
    sharpen: 0.4,
  },

  /** Segmentation model loading (src/try/models.ts). */
  models: {
    modnet: 'models/modnet.onnx',
    /** MODNet test run (a 512 x 683 picture) slower than this = use MediaPipe instead. One
     *  photo is cut out per visit, so a few seconds on a phone are acceptable. */
    slowModnetMs: 3000,
    multiclass: 'models/selfie_multiclass_256x256.tflite',
    light: 'models/selfie_segmenter.tflite',
    cacheName: 'photoone-models-v1',
    /** A first test segmentation slower than this = slow device: use the light model. */
    slowSegmentMs: 1500,
  },
};
