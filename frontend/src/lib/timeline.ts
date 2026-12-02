import {createRemap, type Beat} from './timeRemap';
import {DURATION} from './frames';
import {clamp} from './math';

/**
 * The whole page is one camera move: hero (home photo) → push in to the face
 * with the capture oval → oval goes green and captures (step 1 card) → background
 * sweeps to studio white (step 2 card) → crop to the official size (step 3 card) →
 * a fast rewind to the hero shot for the last line. `u` is scroll progress.
 *
 * Film seconds: 0–5 push in, 5–10 capture, 10–15 clean-up, 15–20 official size.
 */

const END = DURATION;

export const BEATS: Beat[] = [
  [0, 0],
  [0.03, 0], // hero holds briefly while its type fades
  [0.17, 5], // push in to the face, oval appears
  [0.27, 10], // oval turns green, photo captured
  [0.37, 10], // pause on step 1 — detailed card slides in
  [0.49, 15], // background sweeps to white
  [0.59, 15], // pause on step 2 — card
  [0.71, END], // crop to the official size
  [0.81, END], // pause on step 3 — card
  [0.92, 0], // rewind to the wide shot
  [1, 0],
];

export const REMAP = createRemap(BEATS, DURATION);

/** Film seconds each "How it works" step covers: capture, clean-up, official size. */
export const STEP_SPANS: [number, number][] = [
  [0, 10],
  [10, 15],
  [15, END],
];

/** Scroll windows of the detailed step cards (in → fully in → start out → gone). */
export type CardWindow = {inA: number; inB: number; outA: number; outB: number};
export const CARDS: CardWindow[] = [
  {inA: 0.262, inB: 0.292, outA: 0.346, outB: 0.374},
  {inA: 0.482, inB: 0.512, outA: 0.566, outB: 0.594},
  {inA: 0.702, inB: 0.732, outA: 0.786, outB: 0.814},
];

/** 0 → 1 as a card slides in (eased out), 1 → 0 as it leaves (eased in). */
export function cardAmount(u: number, w: CardWindow): number {
  if (u <= w.inA || u >= w.outB) return 0;
  if (u < w.inB) {
    const t = (u - w.inA) / (w.inB - w.inA);
    return 1 - Math.pow(1 - t, 3);
  }
  if (u <= w.outA) return 1;
  const t = (u - w.outA) / (w.outB - w.outA);
  return 1 - t * t * t;
}

/** Hero copy out, guide in/out, outro copy in (scroll progress 0–1). */
export const HERO_OUT: [number, number] = [0.004, 0.035];
export const GUIDE_IN: [number, number] = [0.025, 0.055];
export const GUIDE_OUT: [number, number] = [0.82, 0.85];
export const OUTRO_IN: [number, number] = [0.88, 0.94];

/**
 * Where the face sits in the desktop frame (0–1) at each film second. Phone
 * frames are rendered with the face centred, so they use x = 0.5. Used to
 * keep it in view when the guide narrows the film, and to steer the crop on
 * portrait phones.
 */
export const FOCAL: [t: number, x: number, y: number][] = [
  [0, 0.69, 0.52],
  [5, 0.5, 0.52],
  [10, 0.5, 0.52],
  [15, 0.5, 0.52],
  [END, 0.5, 0.5],
];

export function focalAt(t: number): [number, number] {
  let i = 0;
  while (i < FOCAL.length - 2 && t > FOCAL[i + 1][0]) i++;
  const [t0, x0, y0] = FOCAL[i];
  const [t1, x1, y1] = FOCAL[i + 1];
  const k = clamp((t - t0) / (t1 - t0));
  return [x0 + (x1 - x0) * k, y0 + (y1 - y0) * k];
}
