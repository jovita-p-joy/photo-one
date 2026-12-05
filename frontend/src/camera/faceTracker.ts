/**
 * MediaPipe Face Landmarker in the browser, run on the live <video> about 15 times a second.
 * Model and WASM are served from our own public/ folder (tools/fetch-mediapipe.mjs puts them there).
 */
import {FaceLandmarker, FilesetResolver, type FaceLandmarkerResult, type Matrix} from '@mediapipe/tasks-vision';
import {LIVE} from './config';
import type {FaceSample, Pt} from './liveChecks';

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

async function createLandmarker(): Promise<FaceLandmarker> {
  const fileset = await FilesetResolver.forVisionTasks(WASM_PATH);
  const options = (delegate: 'GPU' | 'CPU') => ({
    baseOptions: {modelAssetPath: MODEL_PATH, delegate},
    runningMode: 'VIDEO' as const,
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
  // Tiny canvas for the face-brightness sample (32x32 px: cheap to read back).
  private lumaCtx = document.createElement('canvas').getContext('2d', {willReadFrequently: true});

  private constructor(private landmarker: FaceLandmarker) {
    if (this.lumaCtx) this.lumaCtx.canvas.width = this.lumaCtx.canvas.height = 32;
  }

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
      onSample(this.toSample(result, video));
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
  }

  // requestVideoFrameCallback fires once per NEW camera frame (Chrome, Safari 15.4+);
  // requestAnimationFrame is the fallback (older Firefox).
  private schedule(tick: () => void) {
    const v = this.video!;
    if ('requestVideoFrameCallback' in v) this.rvfc = v.requestVideoFrameCallback(tick);
    else this.raf = requestAnimationFrame(tick);
  }

  private toSample(r: FaceLandmarkerResult, video: HTMLVideoElement): FaceSample {
    const W = video.videoWidth;
    const H = video.videoHeight;
    const lm = r.faceLandmarks[0];
    const zero = {x: 0, y: 0};
    if (r.faceLandmarks.length !== 1 || !lm) {
      return {faces: r.faceLandmarks.length, rightEye: zero, leftEye: zero, chin: zero, yaw: 0, pitch: 0, blink: 0, luma: null};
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
      luma: this.faceLuma(video, px(FACE_EDGE_RIGHT).x, px(FACE_EDGE_LEFT).x, px(FOREHEAD_TOP).y, px(CHIN).y),
    };
  }

  /** Mean luma of the inner face (cheek edge to cheek edge, forehead to chin, shrunk 15 % so
   *  hair and background are left out), sampled from a 32x32 copy. */
  private faceLuma(video: HTMLVideoElement, x0: number, x1: number, y0: number, y1: number): number | null {
    const ctx = this.lumaCtx;
    if (!ctx) return null;
    const left = Math.min(x0, x1);
    const w = Math.abs(x1 - x0);
    const h = y1 - y0;
    const sx = Math.max(0, left + w * 0.15);
    const sy = Math.max(0, y0 + h * 0.15);
    const sw = Math.min(video.videoWidth - sx, w * 0.7);
    const sh = Math.min(video.videoHeight - sy, h * 0.7);
    if (sw < 4 || sh < 4) return null;
    ctx.drawImage(video, sx, sy, sw, sh, 0, 0, 32, 32);
    const px = ctx.getImageData(0, 0, 32, 32).data;
    let sum = 0;
    for (let i = 0; i < px.length; i += 4) sum += 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
    return sum / (px.length / 4);
  }
}
