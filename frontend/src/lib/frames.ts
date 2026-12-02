/**
 * The film runs off a decoded WebP frame sequence rather than a <video>:
 * scrubbing a <video> means async seeks that drop under fast scrolling, while
 * pre-decoded bitmaps make picking a frame an array index.
 *
 * Source: rendered from one portrait by tools/render_film.py — home photo →
 * guided capture → studio background → official crop. 121 frames at 6 fps
 * (20 s): wide 1600×734 for desktop, tall 720×960 for phones, ~2.3 MB each set.
 */

export const FRAME_COUNT = 121;
export const FPS = 6;
export const DURATION = (FRAME_COUNT - 1) / FPS;

export type FrameSet = 'd' | 'm';

export const frameUrl = (set: FrameSet, i: number) =>
  `${import.meta.env.BASE_URL}frames/${set}/c${String(i + 1).padStart(3, '0')}.webp`;

/** Resting frames first, then every 32nd, every 16th… so a fast scroller always has a neighbour. */
function loadOrder(count: number, priority: number[]): number[] {
  const seen = new Set<number>();
  const order: number[] = [];
  const push = (i: number) => {
    if (i < 0 || i >= count || seen.has(i)) return;
    seen.add(i);
    order.push(i);
  };
  priority.forEach(push);
  for (let stride = 32; stride >= 1; stride /= 2) for (let i = 0; i < count; i += stride) push(i);
  push(count - 1);
  return order;
}

/**
 * Frames are fetched once as compressed blobs (~20 KB each, all kept), but only
 * the ones near the playhead are decoded, off the main thread, into
 * ImageBitmaps. Keeping every frame decoded would need hundreds of MB, so the
 * browser would evict and re-decode them mid-scroll — that was the stutter.
 */
const DECODE_RADIUS = 10;

export class FrameStore {
  private blobs: (Blob | undefined)[] = new Array(FRAME_COUNT);
  private bitmaps = new Map<number, ImageBitmap>();
  private pending = new Set<number>();
  private cancelled = false;
  /** Called whenever a new bitmap becomes drawable. */
  onDecoded: () => void = () => {};

  constructor(
    private set: FrameSet,
    priority: number[],
    private onProgress: (fetched: number) => void,
  ) {
    const queue = loadOrder(FRAME_COUNT, priority);
    let fetched = 0;
    const worker = async () => {
      while (!this.cancelled && queue.length) {
        const i = queue.shift()!;
        try {
          const res = await fetch(frameUrl(this.set, i));
          if (!res.ok) continue;
          this.blobs[i] = await res.blob();
          fetched++;
          this.onProgress(fetched);
          if (i === 0) this.focus(0);
        } catch {
          // A missing frame just means its neighbour gets painted instead.
        }
      }
    };
    for (let k = 0; k < 6; k++) void worker();
  }

  /** Decode the frames around `i` (and drop the far ones). Cheap to call every tick. */
  focus(i: number) {
    for (const [k, bmp] of this.bitmaps) {
      if (Math.abs(k - i) > DECODE_RADIUS + 4) {
        bmp.close();
        this.bitmaps.delete(k);
      }
    }
    for (let d = 0; d <= DECODE_RADIUS; d++) {
      for (const k of d === 0 ? [i] : [i + d, i - d]) {
        if (k < 0 || k >= FRAME_COUNT || this.bitmaps.has(k) || this.pending.has(k)) continue;
        const blob = this.blobs[k];
        if (!blob) continue;
        this.pending.add(k);
        createImageBitmap(blob)
          .then((bmp) => {
            if (this.cancelled) return bmp.close();
            this.bitmaps.set(k, bmp);
            this.onDecoded();
          })
          .catch(() => {})
          .finally(() => this.pending.delete(k));
      }
    }
  }

  /** The decoded frame closest to `i`, if any. */
  nearest(i: number): ImageBitmap | undefined {
    for (let d = 0; d < FRAME_COUNT; d++) {
      const a = this.bitmaps.get(i - d) ?? this.bitmaps.get(i + d);
      if (a) return a;
    }
    return undefined;
  }

  destroy() {
    this.cancelled = true;
    this.bitmaps.forEach((b) => b.close());
    this.bitmaps.clear();
  }
}
