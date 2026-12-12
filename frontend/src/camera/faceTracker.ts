/**
 * MediaPipe Face Landmarker in the browser, run on the live <video> about 15 times a second.
 * Model and WASM are served from our own public/ folder (tools/fetch-mediapipe.mjs puts them there).
 */
import {FaceLandmarker, FilesetResolver, type FaceLandmarkerResult, type Matrix} from '@mediapipe/tasks-vision';
import {LIVE} from './config';
import type {FaceSample, LightSample, Pt} from './liveChecks';

// Landmark numbers, same as backend/engine/face.py.
const IRIS_CENTER_RIGHT = 468; // subject's right eye (image left)
const IRIS_CENTER_LEFT = 473; // subject's left eye (image right)
const CHIN = 152;
const FOREHEAD_TOP = 10;
const FACE_EDGE_RIGHT = 234;
const FACE_EDGE_LEFT = 454;

// Relative to the page (vite base is './'), so it works from any host path.
const WASM_PATH = new URL('./mediapipe/wasm', document.baseURI).href;
const MODEL_PATH = new URL('./models/face_landmarker.task', document.baseURI).href;

async function createLandmarker(runningMode: 'VIDEO' | 'IMAGE' = 'VIDEO'): Promise<FaceLandmarker> {
  const fileset = await FilesetResolver.forVisionTasks(WASM_PATH);
  const options = (delegate: 'GPU' | 'CPU') => ({
    baseOptions: {modelAssetPath: MODEL_PATH, delegate},
    runningMode,
    numFaces: 2, // 2, so we can tell the customer when someone else is in the picture
    outputFaceBlendshapes: true, // eyeBlink scores
    outputFacialTransformationMatrixes: true, // head pose
  });
  try {
    return await FaceLandmarker.createFromOptions(fileset, options('GPU'));
  } catch {
    // No WebGL2 / GPU blocked: the CPU path is slower but still fine at 15 detections/s.
    return await FaceLandmarker.createFromOptions(fileset, options('CPU'));
  }
}

/**
 * (yaw, pitch) in degrees from MediaPipe's 4x4 facial transformation matrix, same maths as
 * engine/face.py pose_from_matrix. In the JS API `data` is COLUMN-major: element (row i, col j)
 * is data[j * 4 + i]. Column 2 = the direction the face points (out of the nose), camera space
 * x right, y UP, z towards the viewer.
 */
export function poseFromMatrix(m: Matrix): {yaw: number; pitch: number} {
  const d = m.data;
  const fx = d[8];
  const fy = d[9];
  const fz = d[10];
  const n = Math.hypot(fx, fy, fz) || 1; // remove the matrix's scale
  const deg = 180 / Math.PI;
  return {yaw: Math.atan2(fx / n, fz / n) * deg, pitch: Math.atan2(fy / n, Math.hypot(fx / n, fz / n)) * deg};
}

export class FaceTracker {
  private stopped = true;
  private last = 0;
  private video: HTMLVideoElement | null = null;
  private rvfc = 0;
  private raf = 0;
  // Tiny canvases for the light samples (cheap to read back): the face at 32x32, the whole
  // frame at 48x48 (squashed to a square: only brightness is read, not shapes).
  private lumaCtx = smallCanvas(FACE_GRID);
  private bgCtx = smallCanvas(BG_GRID);
  // A second landmarker in IMAGE mode for still photos (detectImage). Switching the live one's
  // mode back and forth rebuilds its graph each time (~3 s measured), so it gets its own.
  private still: Promise<FaceLandmarker> | null = null;

  private constructor(private landmarker: FaceLandmarker) {}

  static async create(): Promise<FaceTracker> {
    return new FaceTracker(await createLandmarker());
  }

  /** Calls onSample after each detection (~15/s). The video itself is never paused or waited on. */
  start(video: HTMLVideoElement, onSample: (s: FaceSample) => void): void {
    this.stop();
    this.video = video;
    this.stopped = false;
    const tick = () => {
      if (this.stopped) return;
      this.schedule(tick);
      const now = performance.now();
      // Skip frames until the interval has passed: the camera gives 30-60 frames/s, we use ~15.
      if (now - this.last < LIVE.detectIntervalMs || video.readyState < 2 || !video.videoWidth) return;
      this.last = now;
      let result: FaceLandmarkerResult;
      try {
        result = this.landmarker.detectForVideo(video, now);
      } catch {
        return; // e.g. the frame size changed mid-rotation; the next frame works
      }
      onSample(this.toSample(result, video, video.videoWidth, video.videoHeight));
    };
    this.schedule(tick);
  }

  stop(): void {
    this.stopped = true;
    if (this.video && this.rvfc && 'cancelVideoFrameCallback' in this.video) this.video.cancelVideoFrameCallback(this.rvfc);
    cancelAnimationFrame(this.raf);
    this.rvfc = this.raf = 0;
  }

  close(): void {
    this.stop();
    this.landmarker.close();
    void this.still?.then((l) => l.close()).catch(() => undefined);
  }

  /** Start loading the still-photo landmarker in the background (the model file is cached). */
  prepareStill(): void {
    // One detection on a blank picture right away: the first call sets up the GPU pipeline
    // (~2 s measured), better while the person reads the tips than after "Use this photo".
    this.still ??= createLandmarker('IMAGE').then((l) => {
      const c = document.createElement('canvas');
      c.width = c.height = 64;
      c.getContext('2d')!.fillRect(0, 0, 64, 64);
      l.detect(c);
      return l;
    });
  }

  /**
   * One still photo (canvas or decoded bitmap), measured by the same code as the live frames.
   * Also returns every landmark in photo pixels (the browser demo frames with them).
   */
  async detectImage(image: HTMLCanvasElement | ImageBitmap): Promise<{sample: FaceSample; landmarks: Pt[]}> {
    this.prepareStill();
    const landmarker = await this.still!;
    const W = image.width;
    const H = image.height;
    const r = landmarker.detect(image);
    const lm = r.faceLandmarks.length === 1 ? r.faceLandmarks[0] : [];
    return {sample: this.toSample(r, image, W, H), landmarks: lm.map((p) => ({x: p.x * W, y: p.y * H}))};
  }

  // requestVideoFrameCallback fires once per NEW camera frame (Chrome, Safari 15.4+);
  // requestAnimationFrame is the fallback (older Firefox).
  private schedule(tick: () => void) {
    const v = this.video!;
    if ('requestVideoFrameCallback' in v) this.rvfc = v.requestVideoFrameCallback(tick);
    else this.raf = requestAnimationFrame(tick);
  }

  /** One detection as a FaceSample. `src` is what was detected on (video frame or still photo),
   *  W x H its size in pixels. */
  private toSample(r: FaceLandmarkerResult, src: Source, W: number, H: number): FaceSample {
    const lm = r.faceLandmarks[0];
    const zero = {x: 0, y: 0};
    if (r.faceLandmarks.length !== 1 || !lm) {
      return {faces: r.faceLandmarks.length, rightEye: zero, leftEye: zero, chin: zero, yaw: 0, pitch: 0, blink: 0, light: null};
    }
    // Landmarks are 0-1 of the frame: convert to frame pixels.
    const px = (i: number): Pt => ({x: lm[i].x * W, y: lm[i].y * H});
    const pose = r.facialTransformationMatrixes?.[0] ? poseFromMatrix(r.facialTransformationMatrixes[0]) : {yaw: 0, pitch: 0};
    const shapes = r.faceBlendshapes?.[0]?.categories ?? [];
    const score = (name: string) => shapes.find((c) => c.categoryName === name)?.score ?? 0;
    return {
      faces: 1,
      rightEye: px(IRIS_CENTER_RIGHT),
      leftEye: px(IRIS_CENTER_LEFT),
      chin: px(CHIN),
      yaw: pose.yaw,
      pitch: pose.pitch,
      blink: Math.max(score('eyeBlinkLeft'), score('eyeBlinkRight')),
      light: this.light(src, W, H, px(FACE_EDGE_RIGHT).x, px(FACE_EDGE_LEFT).x, px(FOREHEAD_TOP).y, px(CHIN).y),
    };
  }

  /**
   * Light on and around the face, in luma 0-255.
   * Face: the inner face (cheek edge to cheek edge, forehead to chin, shrunk 15 % so hair and
   * background are left out), as a whole and as its image-left and image-right halves.
   * Background: the frame beside and above the head, above the chin (below it is the body).
   */
  private light(src: Source, W: number, H: number, x0: number, x1: number, y0: number, y1: number): LightSample | null {
    const ctx = this.lumaCtx;
    const bgCtx = this.bgCtx;
    if (!ctx || !bgCtx) return null;
    const left = Math.min(x0, x1);
    const w = Math.abs(x1 - x0);
    const h = y1 - y0;
    const sx = Math.max(0, left + w * 0.15);
    const sy = Math.max(0, y0 + h * 0.15);
    const sw = Math.min(W - sx, w * 0.7);
    const sh = Math.min(H - sy, h * 0.7);
    if (sw < 4 || sh < 4) return null;

    // Face: mean of each half of the 32x32 copy.
    ctx.drawImage(src, sx, sy, sw, sh, 0, 0, FACE_GRID, FACE_GRID);
    const face = ctx.getImageData(0, 0, FACE_GRID, FACE_GRID).data;
    let sumL = 0;
    let sumR = 0;
    for (let i = 0, p = 0; i < face.length; i += 4, p++) {
      const y = luma(face, i);
      if (p % FACE_GRID < FACE_GRID / 2) sumL += y;
      else sumR += y;
    }
    const half = (FACE_GRID * FACE_GRID) / 2;

    // Background: every cell of the 48x48 copy whose centre is above the chin and outside the
    // head (the face box widened by half a face each side and raised for hair or a head
    // covering).
    bgCtx.drawImage(src, 0, 0, W, H, 0, 0, BG_GRID, BG_GRID);
    const bg = bgCtx.getImageData(0, 0, BG_GRID, BG_GRID).data;
    const headL = left - w * 0.5;
    const headR = left + w * 1.5;
    const headTop = y0 - h * 0.8;
    let bgSum = 0;
    let bgN = 0;
    let clipped = 0;
    for (let i = 0, p = 0; i < bg.length; i += 4, p++) {
      const cx = ((p % BG_GRID) + 0.5) * (W / BG_GRID);
      const cy = (Math.floor(p / BG_GRID) + 0.5) * (H / BG_GRID);
      if (cy >= y1 || (cx >= headL && cx <= headR && cy >= headTop)) continue;
      const y = luma(bg, i);
      bgSum += y;
      bgN++;
      if (y >= LIVE.backlightClipLuma) clipped++;
    }

    return {
      face: (sumL + sumR) / (2 * half),
      faceLeft: sumL / half,
      faceRight: sumR / half,
      // No background visible (face fills the frame): report it as matching the face.
      bg: bgN ? bgSum / bgN : (sumL + sumR) / (2 * half),
      bgClipped: bgN ? clipped / bgN : 0,
    };
  }
}

/** What a sample is measured on: a camera frame or a still photo. */
type Source = HTMLVideoElement | HTMLCanvasElement | ImageBitmap;

const FACE_GRID = 32;
const BG_GRID = 48;

function smallCanvas(size: number): CanvasRenderingContext2D | null {
  const ctx = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  if (ctx) ctx.canvas.width = ctx.canvas.height = size;
  return ctx;
}

/** Rec. 601 luma of the RGBA pixel at byte offset i (Rec. 601 weights). */
const luma = (px: Uint8ClampedArray, i: number) => 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
