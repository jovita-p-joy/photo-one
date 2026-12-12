/**
 * The demo's person segmenter, loaded in the background while the tips show.
 *
 * - The 16 MB multiclass selfie model (background, hair, body skin, face skin, clothes,
 *   others) is downloaded with fetch, so the page can show a progress bar, and kept in the
 *   Cache Storage API: a second visit reads it from the device, no download.
 * - If it cannot be downloaded or created, or a first test run is too slow for this device
 *   (TRY.models.slowSegmentMs), the 0.25 MB selfie model is used instead (person / background
 *   only: no hair class, a little softer hair).
 * Both are served by this site (public/models, fetched at build time by
 * tools/fetch-mediapipe.mjs): no CDN at runtime, and the photo is never sent anywhere.
 */
import {FilesetResolver, ImageSegmenter} from '@mediapipe/tasks-vision';
import {TRY} from './config';

const WASM_PATH = new URL('./mediapipe/wasm', document.baseURI).href;
const url = (path: string) => new URL(`./${path}`, document.baseURI).href;

export type Segmenter = {
  segmenter: ImageSegmenter;
  /** "multiclass": masks per class, [0] = background, [1] = hair. "light": one person mask. */
  kind: 'multiclass' | 'light';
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

function create(fileset: Awaited<ReturnType<typeof FilesetResolver.forVisionTasks>>, model: {bytes?: Uint8Array; path?: string}) {
  // CPU (XNNPACK): faster than the GPU delegate for one still image here, and the same choice
  // as the camera's live preview (studioBackdrop.ts).
  return ImageSegmenter.createFromOptions(fileset, {
    baseOptions: model.bytes ? {modelAssetBuffer: model.bytes, delegate: 'CPU'} : {modelAssetPath: url(model.path!), delegate: 'CPU'},
    runningMode: 'IMAGE',
    outputConfidenceMasks: true,
    outputCategoryMask: false,
  });
}

/** Time one segmentation of a small test picture (the first run also warms the model up). */
function testRunMs(s: ImageSegmenter): number {
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const g = c.getContext('2d')!;
  g.fillStyle = '#888';
  g.fillRect(0, 0, 256, 256);
  s.segment(c).close(); // warm-up (first run includes one-off setup)
  const t = performance.now();
  s.segment(c).close();
  return performance.now() - t;
}

/** Load the best segmenter this device handles. Never rejects unless both models fail. */
export async function loadSegmenter(onProgress: (p: LoadProgress) => void): Promise<Segmenter> {
  const fileset = await FilesetResolver.forVisionTasks(WASM_PATH);
  try {
    const bytes = await modelBytes(TRY.models.multiclass, onProgress);
    const segmenter = await create(fileset, {bytes});
    const ms = testRunMs(segmenter);
    if (ms <= TRY.models.slowSegmentMs) return {segmenter, kind: 'multiclass'};
    console.info(`[try] multiclass model too slow here (${ms.toFixed(0)} ms): using the light model`);
    segmenter.close();
  } catch (e) {
    console.info('[try] multiclass model unavailable, using the light model:', e);
  }
  return {segmenter: await create(fileset, {path: TRY.models.light}), kind: 'light'};
}
