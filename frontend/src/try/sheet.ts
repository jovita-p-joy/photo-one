/**
 * 4 x 6 inch print sheet with cut marks: a port of backend/engine/sheet.py (same layout
 * numbers, TRY.sheet = engine SHEET_*). The layout maths is pure (unit-tested); drawing uses a
 * canvas.
 */
import {TRY} from './config';

const S = TRY.sheet;

export function sheetSize(): {w: number; h: number} {
  return {w: Math.round(S.widthIn * S.dpi), h: Math.round(S.heightIn * S.dpi)};
}

/** One print photo on the sheet, in sheet pixels (mm at the sheet's dpi). */
export function photoOnSheet(): {w: number; h: number} {
  return {w: Math.round((TRY.print.widthMm / 25.4) * S.dpi), h: Math.round((TRY.print.heightMm / 25.4) * S.dpi)};
}

/** Columns and rows of copies that fit inside the margins, above the text strip, with a gap
 *  between copies (where the cut marks go). */
export function sheetLayout(pw: number, ph: number): {cols: number; rows: number} {
  const {w, h} = sheetSize();
  const usableW = w - 2 * S.marginPx;
  const usableH = h - 2 * S.marginPx - S.textStripPx;
  const cols = Math.max(0, Math.floor((usableW + S.gapPx) / (pw + S.gapPx)));
  const rows = Math.max(0, Math.floor((usableH + S.gapPx) / (ph + S.gapPx)));
  return {cols, rows};
}

/** The sheet as a canvas: copies centred in the usable area, grey cut marks at every corner
 *  (outside the photo, in the gap), and the demo note in the strip at the bottom. */
export function drawSheet(photo: CanvasImageSource, note: string): HTMLCanvasElement {
  const {w, h} = sheetSize();
  const {w: pw, h: ph} = photoOnSheet();
  const {cols, rows} = sheetLayout(pw, ph);
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  const g = c.getContext('2d')!;
  g.fillStyle = '#fff';
  g.fillRect(0, 0, w, h);
  g.imageSmoothingQuality = 'high';

  const gridW = cols * pw + (cols - 1) * S.gapPx;
  const gridH = rows * ph + (rows - 1) * S.gapPx;
  const x0 = Math.round((w - gridW) / 2);
  const y0 = Math.round(S.marginPx + (h - 2 * S.marginPx - S.textStripPx - gridH) / 2);
  g.strokeStyle = S.cutMarkColour;
  g.lineWidth = 2;
  for (let r = 0; r < rows; r++) {
    for (let col = 0; col < cols; col++) {
      const x = x0 + col * (pw + S.gapPx);
      const y = y0 + r * (ph + S.gapPx);
      g.drawImage(photo, x, y, pw, ph);
      cutMarks(g, x, y, pw, ph);
    }
  }
  g.fillStyle = S.textColour;
  g.font = `${S.textSizePx}px system-ui, sans-serif`;
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  g.fillText(note, w / 2, h - S.marginPx - S.textStripPx / 2);
  return c;
}

/** Short lines continuing each edge of the photo outwards from its four corners. */
function cutMarks(g: CanvasRenderingContext2D, x: number, y: number, pw: number, ph: number) {
  const L = S.cutMarkPx;
  const gap = 3; // not touching the photo
  g.beginPath();
  for (const [cx, sx] of [
    [x, -1],
    [x + pw, 1],
  ] as const) {
    for (const [cy, sy] of [
      [y, -1],
      [y + ph, 1],
    ] as const) {
      g.moveTo(cx + sx * gap, cy);
      g.lineTo(cx + sx * (gap + L), cy); // horizontal, outward
      g.moveTo(cx, cy + sy * gap);
      g.lineTo(cx, cy + sy * (gap + L)); // vertical, outward
    }
  }
  g.stroke();
}
