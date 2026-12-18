/**
 * Image maths for the demo's cut-out, on plain Float32Arrays (no DOM, so it is unit-tested).
 *
 * Why these steps: the model's mask (MODNet 512 px, MediaPipe 256 px) is coarser than the
 * photo, so on its own it gives a soft outline and a grey rim of old wall around hair and
 * shoulders.
 * - MODNet gate (gateMatte): MODNet's matte limited to where MediaPipe sees a person.
 * - Guided filter (He et al., "Guided Image Filtering"): the mask is refined against the
 *   photo itself, at the full output resolution, so the edge follows the real outline and hair.
 * - Foreground colour (decontamination): at the edge a pixel is part person, part wall. Its
 *   colour is replaced by the nearby person colour, a blur of the photo weighted by alpha^4
 *   (solid person pixels count, wall-tinted ones barely), so no wall colour reaches the white.
 */

/** Mean over a (2r+1) x (2r+1) window, clamped at the edges (O(n) running sums). */
export function boxBlur(src: Float32Array, w: number, h: number, r: number): Float32Array {
  const tmp = new Float32Array(w * h);
  const out = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    const row = y * w;
    let sum = 0;
    let n = 0;
    for (let x = 0; x <= Math.min(r, w - 1); x++, n++) sum += src[row + x];
    for (let x = 0; x < w; x++) {
      tmp[row + x] = sum / n;
      const add = x + r + 1;
      const sub = x - r;
      if (add < w) (sum += src[row + add]), n++;
      if (sub >= 0) (sum -= src[row + sub]), n--;
    }
  }
  // Columns: one running sum per column, updated a whole row at a time (reads memory in
  // order; walking down each column separately was 3-4x slower at full output size).
  const sums = new Float64Array(w);
  let n = 0;
  for (let y = 0; y <= Math.min(r, h - 1); y++, n++) {
    const row = y * w;
    for (let x = 0; x < w; x++) sums[x] += tmp[row + x];
  }
  for (let y = 0; y < h; y++) {
    const row = y * w;
    const inv = 1 / n;
    for (let x = 0; x < w; x++) out[row + x] = sums[x] * inv;
    const add = y + r + 1;
    const sub = y - r;
    if (add < h) {
      const ra = add * w;
      for (let x = 0; x < w; x++) sums[x] += tmp[ra + x];
      n++;
    }
    if (sub >= 0) {
      const rs = sub * w;
      for (let x = 0; x < w; x++) sums[x] -= tmp[rs + x];
      n--;
    }
  }
  return out;
}

/** Halve both sides (2 x 2 mean; an odd last row/column is repeated). */
export function half(src: Float32Array, w: number, h: number): {data: Float32Array; w: number; h: number} {
  const hw = Math.ceil(w / 2);
  const hh = Math.ceil(h / 2);
  const out = new Float32Array(hw * hh);
  for (let y = 0; y < hh; y++) {
    const y0 = 2 * y;
    const y1 = Math.min(y0 + 1, h - 1);
    for (let x = 0; x < hw; x++) {
      const x0 = 2 * x;
      const x1 = Math.min(x0 + 1, w - 1);
      out[y * hw + x] = (src[y0 * w + x0] + src[y0 * w + x1] + src[y1 * w + x0] + src[y1 * w + x1]) / 4;
    }
  }
  return {data: out, w: hw, h: hh};
}

/** Bilinear value of `src` (sw x sh) at the position of full-size pixel (x, y) when the full
 *  image is dw x dh (pixel centres aligned). */
export function sampleAt(src: Float32Array, sw: number, sh: number, dw: number, dh: number, x: number, y: number): number {
  const fx = Math.min(Math.max(((x + 0.5) * sw) / dw - 0.5, 0), sw - 1);
  const fy = Math.min(Math.max(((y + 0.5) * sh) / dh - 0.5, 0), sh - 1);
  const x0 = Math.floor(fx);
  const y0 = Math.floor(fy);
  const x1 = Math.min(x0 + 1, sw - 1);
  const y1 = Math.min(y0 + 1, sh - 1);
  const tx = fx - x0;
  const ty = fy - y0;
  const top = src[y0 * sw + x0] * (1 - tx) + src[y0 * sw + x1] * tx;
  const bot = src[y1 * sw + x0] * (1 - tx) + src[y1 * sw + x1] * tx;
  return top * (1 - ty) + bot * ty;
}

/**
 * Bilinear upsampling of a whole array to dw x dh (pixel centres aligned, like sampleAt), with
 * the column indices and weights computed once: much faster than sampleAt per pixel.
 */
export function upsample(src: Float32Array, sw: number, sh: number, dw: number, dh: number): Float32Array {
  const x0 = new Int32Array(dw);
  const x1 = new Int32Array(dw);
  const tx = new Float32Array(dw);
  for (let x = 0; x < dw; x++) {
    const fx = Math.min(Math.max(((x + 0.5) * sw) / dw - 0.5, 0), sw - 1);
    x0[x] = Math.floor(fx);
    x1[x] = Math.min(x0[x] + 1, sw - 1);
    tx[x] = fx - x0[x];
  }
  const out = new Float32Array(dw * dh);
  for (let y = 0; y < dh; y++) {
    const fy = Math.min(Math.max(((y + 0.5) * sh) / dh - 0.5, 0), sh - 1);
    const r0 = Math.floor(fy) * sw;
    const r1 = Math.min(Math.floor(fy) + 1, sh - 1) * sw;
    const ty = fy - Math.floor(fy);
    const row = y * dw;
    for (let x = 0; x < dw; x++) {
      const a = src[r0 + x0[x]] + (src[r0 + x1[x]] - src[r0 + x0[x]]) * tx[x];
      const b = src[r1 + x0[x]] + (src[r1 + x1[x]] - src[r1 + x0[x]]) * tx[x];
      out[row + x] = a + (b - a) * ty;
    }
  }
  return out;
}

/**
 * Guided filter coefficients (already window-averaged): q = A * I + B, all inputs 0-1.
 * Computed on whatever size is given (the caller passes the half-size guide and mask, then
 * applies A and B at full size: the fast guided filter).
 */
export function guidedCoefficients(I: Float32Array, p: Float32Array, w: number, h: number, r: number, eps: number) {
  const n = w * h;
  const Ip = new Float32Array(n);
  const II = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    Ip[i] = I[i] * p[i];
    II[i] = I[i] * I[i];
  }
  const mI = boxBlur(I, w, h, r);
  const mp = boxBlur(p, w, h, r);
  const mIp = boxBlur(Ip, w, h, r);
  const mII = boxBlur(II, w, h, r);
  const a = new Float32Array(n);
  const b = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const varI = mII[i] - mI[i] * mI[i];
    const cov = mIp[i] - mI[i] * mp[i];
    a[i] = cov / (varI + eps);
    b[i] = mp[i] - a[i] * mI[i];
  }
  return {A: boxBlur(a, w, h, r), B: boxBlur(b, w, h, r)};
}

/** Smooth 0 -> 1 between lo and hi (0 below lo, 1 above hi). */
export function smoothstep(lo: number, hi: number, v: number): number {
  const t = Math.min(Math.max((v - lo) / (hi - lo), 0), 1);
  return t * t * (3 - 2 * t);
}

/**
 * Nearby person colour for each pixel, one channel: blur(I * w) / blur(w) with w = alpha^4.
 * Where there is no person nearby at all, the pixel's own value is kept.
 */
export function foregroundColour(channel: Float32Array, alpha: Float32Array, w: number, h: number, r: number): Float32Array {
  const n = w * h;
  const wt = new Float32Array(n);
  const cw = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const a2 = alpha[i] * alpha[i];
    wt[i] = a2 * a2;
    cw[i] = channel[i] * wt[i];
  }
  const sw = boxBlur(wt, w, h, r);
  const sc = boxBlur(cw, w, h, r);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) out[i] = sw[i] > 1e-4 ? sc[i] / sw[i] : channel[i];
  return out;
}

/** Largest value in a (2r+1) x (2r+1) window, clamped at the edges (dilation of a grey mask).
 *  Separable: rows, then columns. O(n * r): fine at the 512 px mask size. */
export function maxFilter(src: Float32Array, w: number, h: number, r: number): Float32Array {
  if (r <= 0) return src.slice();
  const tmp = new Float32Array(w * h);
  const out = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    const row = y * w;
    for (let x = 0; x < w; x++) {
      let m = 0;
      for (let k = Math.max(0, x - r), e = Math.min(w - 1, x + r); k <= e; k++) if (src[row + k] > m) m = src[row + k];
      tmp[row + x] = m;
    }
  }
  for (let x = 0; x < w; x++) {
    for (let y = 0; y < h; y++) {
      let m = 0;
      for (let k = Math.max(0, y - r), e = Math.min(h - 1, y + r); k <= e; k++) if (tmp[k * w + x] > m) m = tmp[k * w + x];
      out[y * w + x] = m;
    }
  }
  return out;
}

/**
 * MODNet's matte, limited to where the person segmenter sees a person.
 * MODNet gives the fine edge (hair) but can keep an object touching the person; the selfie
 * model knows what a person is but its edge is coarse. So: gate = the person confidence
 * ramped (lo -> hi), widened by `dilateR` px (so it never cuts into MODNet's hair edge) and
 * softened by `softenR` px (two box blurs, close to a Gaussian); alpha = min(matte, gate).
 * Tuned on a webcam photo with a sofa behind the shoulders (docs/DECISIONS.md).
 */
export function gateMatte(matte: Float32Array, person: Float32Array, w: number, h: number, lo: number, hi: number, dilateR: number, softenR: number): Float32Array {
  const n = w * h;
  const ramp = new Float32Array(n);
  for (let i = 0; i < n; i++) ramp[i] = Math.min(Math.max((person[i] - lo) / (hi - lo), 0), 1);
  let gate = maxFilter(ramp, w, h, dilateR);
  if (softenR > 0) gate = boxBlur(boxBlur(gate, w, h, softenR), w, h, softenR);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) out[i] = Math.min(Math.min(Math.max(matte[i], 0), 1), gate[i]);
  return out;
}
