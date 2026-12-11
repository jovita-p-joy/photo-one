/**
 * Live "Studio preview": the camera view with the background replaced by the colour the server
 * will put there (studio white, or the document's light grey), so the customer sees roughly the
 * final look while framing. PREVIEW ONLY: the captured photo is still the untouched full-size
 * camera frame (capture.ts reads the <video>), and the server does the real background removal.
 *
 * How (per new camera frame):
 * 1. The video is drawn small (LIVE.segment.width*) and MediaPipe ImageSegmenter (selfie
 *    segmenter) gives a person-confidence mask for it, about 256 x 144 values.
 * 2. The mask is blended with the previous ones (steadier edge), mapped through a smoothstep
 *    (soft ramp at the edge) and written as the alpha of a small canvas.
 * 3. On the full-size preview canvas: the video, then "destination-in" with the small mask
 *    scaled up (bilinear scaling = a soft edge for free), then the background colour drawn
 *    BEHIND it ("destination-over").
 * Segmentation runs at most ~15 times a second, less on a slow device (LIVE.segment.busyShare);
 * the drawing still follows every camera frame, with the latest mask.
 */
import {FilesetResolver, ImageSegmenter, type ImageSegmenterResult} from '@mediapipe/tasks-vision';
import {LIVE} from './config';

const WASM_PATH = new URL('./mediapipe/wasm', document.baseURI).href;
const MODEL_PATH = new URL('./models/selfie_segmenter.tflite', document.baseURI).href;

const WARMUP_MASKS = 3;

/** A phone or tablet (touch first): smaller mask, smaller drawing. */
const isPhone = () => matchMedia('(pointer: coarse)').matches;

async function createSegmenter(): Promise<ImageSegmenter> {
  const fileset = await FilesetResolver.forVisionTasks(WASM_PATH);
  const options = (delegate: 'GPU' | 'CPU') => ({
    baseOptions: {modelAssetPath: MODEL_PATH, delegate},
    runningMode: 'VIDEO' as const,
    outputConfidenceMasks: true,
    outputCategoryMask: false,
  });
  // CPU (XNNPACK), not GPU: measured on a laptop, the GPU delegate took 0.8-1 s per mask (reading
  // the mask back from the GPU every frame stalls it, and the face tracker shares that GPU);
  // the CPU delegate takes 20-30 ms.
  return await ImageSegmenter.createFromOptions(fileset, options('CPU'));
}

export class StudioBackdrop {
  private stopped = true;
  private video: HTMLVideoElement | null = null;
  private out: CanvasRenderingContext2D | null = null;
  private rvfc = 0;
  private raf = 0;
  private segAvgMs = 0;
  private segCount = 0;
  private lastSegAt = -Infinity;
  private lastTs = 0;
  // Small copy of the video (segmenter input) and the small alpha mask.
  private inCtx = canvas2d();
  private maskCtx = canvas2d();
  private maskImg: ImageData | null = null;
  /** Blended person confidence, 0-1, one per small-canvas pixel. */
  private conf: Float32Array | null = null;
  private hasMask = false;
  private colour = '#FFFFFF';

  private constructor(private segmenter: ImageSegmenter) {}

  /** Time between two segmentations: at least minIntervalMs, longer on a slow device so the
   *  segmentation never takes more than busyShare of the main thread's time. */
  private get segInterval(): number {
    return Math.max(LIVE.segment.minIntervalMs, this.segAvgMs / LIVE.segment.busyShare);
  }

  /** For the ?debug=1 panel: average ms per segmentation and ms between two of them. */
  get stats(): {ms: number; interval: number} {
    return {ms: this.segAvgMs, interval: this.segInterval};
  }

  static async create(): Promise<StudioBackdrop> {
    return new StudioBackdrop(await createSegmenter());
  }

  /** Draws the studio preview of `video` into `canvas` until stop(). */
  start(video: HTMLVideoElement, canvas: HTMLCanvasElement, colour: string): void {
    this.stop();
    this.video = video;
    this.out = canvas.getContext('2d');
    this.colour = colour;
    this.stopped = false;
    this.hasMask = false;
    this.conf = null;
    this.segCount = 0;
    this.segAvgMs = 0;
    // Clear what the last run left (the video shows through until the first mask).
    this.out?.clearRect(0, 0, canvas.width, canvas.height);
    const tick = () => {
      if (this.stopped) return;
      this.schedule(tick);
      if (video.readyState >= 2 && video.videoWidth) this.frame(video);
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
    this.segmenter.close();
  }

  private schedule(tick: () => void) {
    const v = this.video!;
    if ('requestVideoFrameCallback' in v) this.rvfc = v.requestVideoFrameCallback(tick);
    else this.raf = requestAnimationFrame(tick);
  }

  private frame(video: HTMLVideoElement) {
    const out = this.out;
    const inCtx = this.inCtx;
    const maskCtx = this.maskCtx;
    if (!out || !inCtx || !maskCtx) return;
    const W = video.videoWidth;
    const H = video.videoHeight;

    // Sizes: the small mask canvas keeps the frame's shape; the preview canvas is the frame,
    // capped at drawLongSide (it is shown scaled to the screen anyway).
    const phone = isPhone();
    const sw = phone ? LIVE.segment.widthPhone : LIVE.segment.widthDesktop;
    const sh = Math.max(1, Math.round((sw * H) / W));
    const long = phone ? LIVE.segment.drawLongSidePhone : LIVE.segment.drawLongSide;
    const k = Math.min(1, long / Math.max(W, H));
    const dw = Math.round(W * k);
    const dh = Math.round(H * k);
    if (inCtx.canvas.width !== sw || inCtx.canvas.height !== sh) {
      inCtx.canvas.width = sw;
      inCtx.canvas.height = sh;
      this.conf = null;
      this.hasMask = false;
    }
    if (out.canvas.width !== dw || out.canvas.height !== dh) {
      out.canvas.width = dw;
      out.canvas.height = dh;
    }

    // 1. Segment, at most every segInterval ms; the drawing below follows every camera frame
    // with the latest mask.
    const now = performance.now();
    if (now - this.lastSegAt >= this.segInterval) {
      this.lastSegAt = now;
      inCtx.drawImage(video, 0, 0, sw, sh);
      // VIDEO mode needs strictly increasing timestamps.
      const ts = Math.max(now, this.lastTs + 1);
      this.lastTs = ts;
      try {
        this.segmenter.segmentForVideo(inCtx.canvas, ts, (r) => this.takeMask(r));
      } catch {
        // e.g. the frame size changed mid-rotation: keep the last mask, try again next time
      }
      // The first masks include the model's warm-up (hundreds of ms): left out of the average,
      // or the cadence would start far too slow.
      const took = performance.now() - now;
      if (++this.segCount > WARMUP_MASKS) this.segAvgMs = this.segAvgMs ? 0.8 * this.segAvgMs + 0.2 * took : took;
    }
    if (!this.hasMask) {
      out.clearRect(0, 0, dw, dh); // the plain video shows until the first mask
      return;
    }

    // 2-3. Person over the background colour.
    out.globalCompositeOperation = 'source-over';
    out.drawImage(video, 0, 0, dw, dh);
    out.globalCompositeOperation = 'destination-in';
    out.imageSmoothingEnabled = true;
    out.imageSmoothingQuality = 'high';
    out.drawImage(maskCtx.canvas, 0, 0, dw, dh);
    out.globalCompositeOperation = 'destination-over';
    out.fillStyle = this.colour;
    out.fillRect(0, 0, dw, dh);
    out.globalCompositeOperation = 'source-over';
  }

  /** Mask -> blended confidence -> the small canvas's alpha. Runs inside the segmenter's
   *  callback: the mask's memory is only valid there. */
  private takeMask(r: ImageSegmenterResult) {
    const masks = r.confidenceMasks;
    // selfie_segmenter has one mask (person confidence); a multi-class model puts the
    // background first, so the person is the last one either way.
    const m = masks?.[masks.length - 1];
    const ctx = this.maskCtx;
    if (!m || !ctx) return;
    // The mask canvas follows the mask's own size (normally the input's).
    const {width: mw, height: mh} = m;
    if (ctx.canvas.width !== mw || ctx.canvas.height !== mh || !this.maskImg) {
      ctx.canvas.width = mw;
      ctx.canvas.height = mh;
      this.maskImg = ctx.createImageData(mw, mh);
      this.conf = null;
    }
    const fresh = m.getAsFloat32Array();
    const n = mw * mh;
    const a = LIVE.segment.temporal;
    if (!this.conf || this.conf.length !== n) this.conf = Float32Array.from(fresh);
    else for (let i = 0; i < n; i++) this.conf[i] = a * fresh[i] + (1 - a) * this.conf[i];

    const {edgeLo: lo, edgeHi: hi} = LIVE.segment;
    const px = this.maskImg.data;
    for (let i = 0; i < n; i++) {
      // smoothstep(lo, hi, conf): a soft but quick ramp from background to person.
      const t = Math.min(1, Math.max(0, (this.conf[i] - lo) / (hi - lo)));
      px[i * 4 + 3] = Math.round(t * t * (3 - 2 * t) * 255);
    }
    ctx.putImageData(this.maskImg, 0, 0);
    this.hasMask = true;
  }
}

function canvas2d(): CanvasRenderingContext2D | null {
  return document.createElement('canvas').getContext('2d', {willReadFrequently: true});
}
