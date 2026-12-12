/**
 * Framing of the demo's studio photo: a 3:4 box in the photo's pixel coordinates.
 * Pure (no DOM), so it is unit-tested (unit/framing.test.ts).
 *
 * Base = the server's studio crop (backend/engine/crop.py studio_crop): the photo's own framing,
 * a 3:4 box as tall as the photo, centred left-right on the eyes; a photo narrower than 3:4 keeps
 * its width and is cut in height with topMarginPct above the hair. Parts of the box outside the
 * photo become studio white (the person is already cut out onto white).
 * On top of that (decided for the demo, see docs/DECISIONS.md):
 * - head under zoomBelowPct (taken from far away): zoom in to zoomTargetPct, but keep at least
 *   minCropHeightPx of real pixels; stopped early = hint "closer";
 * - head over backAbovePct (too close): never zoom out (there is nothing below the photo to
 *   show), only white at the top and sides; hint "back";
 * - always at least topMarginPct of white above the hair.
 */
import {TRY} from './config';

export type FramingInput = {
  imgW: number;
  imgH: number;
  /** Middle between the eyes (x) and the top of the hair / chin (y), photo pixels. */
  eyeX: number;
  topY: number;
  chinY: number;
};

export type Framing = {
  /** The box in photo pixels; may reach outside the photo (that part is white). */
  x: number;
  y: number;
  w: number;
  h: number;
  /** Head (hair top to chin) as % of the box height. */
  headPct: number;
  zoomed: boolean;
  hint: 'closer' | 'back' | null;
};

export function frame(inp: FramingInput, cfg = TRY.framing, studio = TRY.studio): Framing {
  const {imgW, imgH, eyeX, topY, chinY} = inp;
  const aspect = studio.aspect[0] / studio.aspect[1];
  const margin = studio.topMarginPct / 100;
  const headPx = Math.max(1, chinY - topY);

  // Base: the photo's own framing (as tall as the photo, or as wide for a narrow photo).
  let h = imgH;
  if (h * aspect > imgW) h = imgW / aspect;
  let hint: Framing['hint'] = null;
  let zoomed = false;

  const basePct = (headPx / h) * 100;
  if (basePct < cfg.zoomBelowPct) {
    // Far away: zoom in, but not past the pixel limit (nor past the base box, of course).
    const wanted = headPx / (cfg.zoomTargetPct / 100);
    const limit = Math.min(cfg.minCropHeightPx, h);
    const zoomH = Math.max(wanted, limit);
    if (zoomH < h) {
      h = zoomH;
      zoomed = true;
    }
    if (wanted < limit) hint = 'closer';
  } else if (basePct > cfg.backAbovePct) {
    hint = 'back';
  }

  // Vertical place: topMargin above the hair; never past the photo's bottom (no content there).
  // (Negative y = white above the photo, when the hair is close to its top edge.)
  let y = h < imgH ? Math.min(topY - margin * h, imgH - h) : 0;
  // Hair (nearly) at the top edge: grow the box upwards with white, bottom edge kept.
  if (topY - y < margin * h) {
    const bottom = y + h;
    h = (bottom - topY) / (1 - margin);
    y = bottom - h;
  }
  const w = h * aspect;
  const x = eyeX - w / 2; // face centred left-right; white where it passes a side
  return {x, y, w, h, headPct: (headPx / h) * 100, zoomed, hint};
}
