/**
 * The demo's light finish, as per-channel lookup tables (fast on a phone): white balance and
 * exposure as gains in linear light, like backend/engine/finish.py, but simpler and capped
 * small. Contrast and sharpening are applied in process.ts, on the person only.
 */
import {TRY} from './config';

const F = TRY.finish;

export const toLinear = (v8: number) => {
  const c = v8 / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
};
export const toSrgb8 = (lin: number) => {
  const c = Math.min(Math.max(lin, 0), 1);
  return 255 * (c <= 0.0031308 ? c * 12.92 : 1.055 * c ** (1 / 2.4) - 0.055);
};

/** Rec. 601 luma, the same weights as the camera's checks. */
export const luma = (r: number, g: number, b: number) => 0.299 * r + 0.587 * g + 0.114 * b;

/**
 * White-balance gains (linear, per channel) from the wall's mean colour (0-255): only when the
 * wall is light and nearly grey, so its tint is the light's tint. Brightness kept; each gain
 * within 1 +/- wbMaxGain. [1, 1, 1] otherwise.
 */
export function whiteBalance(wall: [number, number, number] | null): [number, number, number] {
  if (!wall) return [1, 1, 1];
  const [r, g, b] = wall;
  const mean = (r + g + b) / 3;
  const chroma = (Math.max(r, g, b) - Math.min(r, g, b)) / Math.max(mean, 1);
  if (luma(r, g, b) < F.wbWallMinLuma || chroma > F.wbWallMaxChroma) return [1, 1, 1];
  const lin = [toLinear(r), toLinear(g), toLinear(b)];
  const grey = (lin[0] + lin[1] + lin[2]) / 3;
  const cap = (x: number) => Math.min(Math.max(x, 1 - F.wbMaxGain), 1 + F.wbMaxGain);
  return lin.map((c) => cap(grey / Math.max(c, 1e-4))) as [number, number, number];
}

/** Exposure gain (linear) that moves the face's luma towards the target, only when it is
 *  outside the comfortable band, and capped. */
export function exposure(faceLuma: number | null): number {
  if (faceLuma == null || (faceLuma >= F.faceLumaLow && faceLuma <= F.faceLumaHigh)) return 1;
  const g = toLinear(F.faceLumaTarget) / Math.max(toLinear(faceLuma), 1e-4);
  return Math.min(Math.max(g, F.exposureMinGain), F.exposureMaxGain);
}

/** 256-entry table per channel: sRGB in -> sRGB out with the gains applied in linear light. */
export function gainTables(gains: [number, number, number]): Float32Array[] {
  return gains.map((g) => {
    const t = new Float32Array(256);
    for (let v = 0; v < 256; v++) t[v] = toSrgb8(toLinear(v) * g);
    return t;
  });
}
