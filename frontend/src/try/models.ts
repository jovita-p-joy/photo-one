/**
 * The demo's person cut-out models, loaded in the background while the tips show.
 *
 * First choice, MODNet (portrait matting, Apache-2.0, 26 MB, run by onnxruntime-web):
 * - a real soft matte at 512 px (hair strands, not a 256 px blob);
 * - on the GPU (WebGPU) when the browser has it, else WASM on the CPU;
 * - MODNet alone sometimes keeps an object touching the person (a sofa behind the shoulders in
 *   our test), so the 0.25 MB MediaPipe selfie model is run too as a coarse "gate": MODNet
 *   decides the edge, MediaPipe only removes what is clearly not the person (matte.ts gateMatte).
 * Fallback, MediaPipe only (the earlier cut-out): when the browser has no WebGPU (MODNet on
 * one WASM thread is far too slow), MODNet can't be downloaded or created, or its test run is
 * slower than TRY.models.slowModnetMs on this device. Then the 16 MB
 * multiclass model, or the 0.25 MB selfie model on a device too slow even for that.
 * Every file is served by this site (tools/fetch-mediapipe.mjs, at build time): no CDN at
 * runtime, and the photo is never sent anywhere. Downloads are kept in Cache Storage.
 */
import {FilesetResolver, ImageSegmenter} from '@mediapipe/tasks-vision';
import type {InferenceSession, Tensor} from 'onnxruntime-web';
import {TRY} from './config';
import {gateMatte, upsample} from './matte';

const WASM_PATH = new URL('./mediapipe/wasm', document.baseURI).href;
const url = (path: string) => new URL(`./${path}`, document.baseURI).href;

/** Person confidence / alpha (0-1), w x h, row by row. */
export type Mask = {conf: Float32Array; w: number; h: number};

export type Segmenter = {
  /** modnet: MODNet matte gated by the selfie model. multiclass / light: MediaPipe only. */
  kind: 'modnet' | 'multiclass' | 'light';
  /** For the console / DECISIONS measurements: "webgpu", "wasm" or "mediapipe-cpu". */
  backend: string;
  /** The person mask of a picture (the caller draws the region to segment into it). */
  mask(input: HTMLCanvasElement): Promise<Mask>;
  close(): void;
};

export type LoadProgress = {loaded: number; total: number | null};

/** The model file's bytes: from the cache if there, else downloaded (with progress) and cached. */
async function modelBytes(path: string, onProgress: (p: LoadProgress) => void): Promise<Uint8Array> {
  const href = url(path);
  // Cache Storage exists only on HTTPS / localhost; without it the browser's HTTP cache (long
  // max-age, vercel.json) still makes a second visit fast.
  const cache = 'caches' in window ? await caches.open(TRY.models.cacheName).catch(() => null) : null;
  const hit = await cache?.match(href);
  if (hit) {
    const b = new Uint8Array(await hit.arrayBuffer());
    onProgress({loaded: b.length, total: b.length});
    return b;
  }
  const res = await fetch(href);
  if (!res.ok || !res.body) throw new Error(`model download failed: HTTP ${res.status}`);
  const total = Number(res.headers.get('content-length')) || null;
  const reader = res.body.getReader();
  const parts: Uint8Array[] = [];
  let loaded = 0;
  for (;;) {
    const {done, value} = await reader.read();
    if (done) break;
    parts.push(value);
    loaded += value.length;
    onProgress({loaded, total});
  }
  const bytes = new Uint8Array(loaded);
  let at = 0;
  for (const p of parts) {
    bytes.set(p, at);
    at += p.length;
  }
  // Only a complete file goes into the cache (a cut-off download would break the next visit).
  if (cache && (total == null || loaded === total)) {
    await cache.put(href, new Response(bytes, {headers: {'content-type': 'application/octet-stream'}})).catch(() => undefined);
  }
  return bytes;
}

type Fileset = Awaited<ReturnType<typeof FilesetResolver.forVisionTasks>>;

function createMediapipe(fileset: Fileset, model: {bytes?: Uint8Array; path?: string}) {
  // CPU (XNNPACK): faster than the GPU delegate for one still image here, and the same choice
  // as the camera's live preview (studioBackdrop.ts).
  return ImageSegmenter.createFromOptions(fileset, {
    baseOptions: model.bytes ? {modelAssetBuffer: model.bytes, delegate: 'CPU'} : {modelAssetPath: url(model.path!), delegate: 'CPU'},
    runningMode: 'IMAGE',
    outputConfidenceMasks: true,
    outputCategoryMask: false,
  });
}

/** MediaPipe person confidence of a picture. Multiclass: 1 - background (hair, skin, clothes
 *  and accessories such as a head covering all count as person); light: its one person mask. */
function mediapipeMask(s: ImageSegmenter, kind: 'multiclass' | 'light', input: HTMLCanvasElement): Mask {
  const r = s.segment(input);
  try {
    const masks = r.confidenceMasks ?? [];
    if (!masks.length) throw new Error('no mask');
    const m = kind === 'multiclass' ? masks[0] : masks[masks.length - 1];
    const data = m.getAsFloat32Array(); // a view into MediaPipe's memory: copied below
    const conf = new Float32Array(data.length);
    for (let i = 0; i < data.length; i++) conf[i] = kind === 'multiclass' ? 1 - data[i] : data[i];
    return {conf, w: m.width, h: m.height};
  } finally {
    r.close();
  }
}

function mediapipeSegmenter(s: ImageSegmenter, kind: 'multiclass' | 'light'): Segmenter {
  return {kind, backend: 'mediapipe-cpu', mask: async (input) => mediapipeMask(s, kind, input), close: () => s.close()};
}

/** A grey test picture of the given size (only for timing a model). */
function testPicture(w: number, h: number): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  const g = c.getContext('2d')!;
  g.fillStyle = '#888';
  g.fillRect(0, 0, w, h);
  return c;
}

/** Time one run (after a first warm-up run, which includes one-off setup). */
async function testRunMs(seg: Segmenter, input: HTMLCanvasElement): Promise<number> {
  await seg.mask(input);
  const t = performance.now();
  await seg.mask(input);
  return performance.now() - t;
}

// ------------------------------------------------------------------ MODNet

type Ort = typeof import('onnxruntime-web');

/** Does this browser offer a usable WebGPU adapter? */
async function hasWebGpu(): Promise<boolean> {
  const gpu = (navigator as Navigator & {gpu?: {requestAdapter(): Promise<unknown>}}).gpu;
  return Boolean(gpu && (await gpu.requestAdapter().catch(() => null)));
}

/** A MODNet session on WebGPU if this browser has a usable GPU adapter, else on WASM. */
async function modnetSession(ort: Ort, bytes: Uint8Array, gpu: boolean): Promise<{session: InferenceSession; backend: string}> {
  // The runtime's WASM is a hashed asset of our own build (Vite bundles it): no CDN.
  // Threads need cross-origin isolation (SharedArrayBuffer), which this site doesn't have
  // (its headers would block Google Fonts): one thread then, without a failed attempt first.
  ort.env.wasm.numThreads = self.crossOriginIsolated ? Math.min(4, navigator.hardwareConcurrency || 1) : 1;
  if (gpu) {
    try {
      return {session: await ort.InferenceSession.create(bytes, {executionProviders: ['webgpu']}), backend: 'webgpu'};
    } catch (e) {
      console.info('[try] WebGPU unavailable for MODNet, using WASM:', e);
    }
  }
  return {session: await ort.InferenceSession.create(bytes, {executionProviders: ['wasm']}), backend: 'wasm'};
}

/**
 * MODNet's matte of a picture, gated by the selfie model's person mask.
 * Input: RGB scaled to -1..1 (MODNet's training normalisation: (x/255 - 0.5) / 0.5), as
 * 1 x 3 x H x W, both sides multiples of 32 (the network halves the size 5 times). The caller
 * gives a picture of about TRY.matte.modnetShortSide; it is resampled here to the /32 size.
 */
async function modnetMask(ort: Ort, session: InferenceSession, gate: ImageSegmenter, input: HTMLCanvasElement): Promise<Mask> {
  const w = Math.max(32, Math.round(input.width / 32) * 32);
  const h = Math.max(32, Math.round(input.height / 32) * 32);
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  const g = c.getContext('2d', {willReadFrequently: true})!;
  g.imageSmoothingQuality = 'high';
  g.drawImage(input, 0, 0, w, h);
  const px = g.getImageData(0, 0, w, h).data;
  const n = w * h;
  const data = new Float32Array(3 * n); // planar: all R, then all G, then all B
  for (let i = 0; i < n; i++) {
    data[i] = px[i * 4] / 127.5 - 1;
    data[n + i] = px[i * 4 + 1] / 127.5 - 1;
    data[2 * n + i] = px[i * 4 + 2] / 127.5 - 1;
  }
  const feeds: Record<string, Tensor> = {[session.inputNames[0]]: new ort.Tensor('float32', data, [1, 3, h, w])};
  const out = await session.run(feeds);
  const matteT = out[session.outputNames[0]];
  const matte = new Float32Array(matteT.data as Float32Array); // own copy (the tensor is freed)
  matteT.dispose();

  // The gate: the selfie model on the same picture, brought to the matte's size.
  const p = mediapipeMask(gate, 'light', c);
  const person = p.w === w && p.h === h ? p.conf : upsample(p.conf, p.w, p.h, w, h);
  const M = TRY.matte;
  return {conf: gateMatte(matte, person, w, h, M.gateLo, M.gateHi, Math.round(M.gateDilateShare * h), Math.round(M.gateSoftenShare * h)), w, h};
}

async function loadModnet(fileset: Fileset, gpu: boolean, onProgress: (p: LoadProgress) => void): Promise<Segmenter> {
  // Loaded only here (a separate chunk): the camera pages never download it.
  const ort = await import('onnxruntime-web');
  const bytes = await modelBytes(TRY.models.modnet, onProgress);
  const [{session, backend}, gate] = await Promise.all([modnetSession(ort, bytes, gpu), createMediapipe(fileset, {path: TRY.models.light})]);
  return {
    kind: 'modnet',
    backend,
    mask: (input) => modnetMask(ort, session, gate, input),
    close: () => {
      void session.release();
      gate.close();
    },
  };
}

/** Load the best segmenter this device handles. Never rejects unless every model fails. */
export async function loadSegmenter(onProgress: (p: LoadProgress) => void): Promise<Segmenter> {
  const fileset = await FilesetResolver.forVisionTasks(WASM_PATH);
  // MODNet on one WASM thread took 8.4 s on a fast laptop (WebGPU: under 0.5 s), far over
  // slowModnetMs: without WebGPU (or WASM threads, which need cross-origin isolation) it is
  // not even downloaded (33 MB saved), and MediaPipe is used straight away.
  const gpu = await hasWebGpu();
  if (gpu || self.crossOriginIsolated) {
    try {
      const seg = await loadModnet(fileset, gpu, onProgress);
      const side = TRY.matte.modnetShortSide;
      const ms = await testRunMs(seg, testPicture(side, Math.round((side * 4) / 3)));
      console.info(`[try] MODNet test run ${ms.toFixed(0)} ms on ${seg.backend}`);
      if (ms <= TRY.models.slowModnetMs) return seg;
      console.info('[try] MODNet too slow on this device: using MediaPipe');
      seg.close();
    } catch (e) {
      console.info('[try] MODNet unavailable, using MediaPipe:', e);
    }
  } else console.info('[try] no WebGPU: MediaPipe cut-out');
  try {
    const bytes = await modelBytes(TRY.models.multiclass, onProgress);
    const seg = mediapipeSegmenter(await createMediapipe(fileset, {bytes}), 'multiclass');
    const ms = await testRunMs(seg, testPicture(256, 256));
    if (ms <= TRY.models.slowSegmentMs) return seg;
    console.info(`[try] multiclass model too slow here (${ms.toFixed(0)} ms): using the light model`);
    seg.close();
  } catch (e) {
    console.info('[try] multiclass model unavailable, using the light model:', e);
  }
  return mediapipeSegmenter(await createMediapipe(fileset, {path: TRY.models.light}), 'light');
}
