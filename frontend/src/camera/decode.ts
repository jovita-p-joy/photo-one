/**
 * Open a photo file at its FULL resolution, the right way up, in any browser.
 *
 * - The result is an ImageBitmap, not a canvas: a phone photo can be 24 MP, larger than the
 *   biggest canvas iOS Safari allows (16.7 MP). Canvases are only made later, at output size.
 * - JPEG / PNG / WebP: the browser decodes them; imageOrientation 'from-image' applies the
 *   EXIF rotation (phone photos are often stored sideways).
 * - HEIC / HEIF (iPhone): Safari decodes it itself. Other browsers (Chrome on Android or
 *   Windows) cannot, so then the libheif decoder (heic-to, about 3 MB) is loaded, only at
 *   that moment. libheif applies the HEIC's own rotation.
 * - Each file is decoded once: the camera page's quick check and the demo's processing share
 *   the result (WeakMap: it is freed together with the file).
 */
const cache = new WeakMap<Blob, Promise<ImageBitmap>>();

export class UnreadablePhoto extends Error {}

export function decodePhoto(blob: Blob): Promise<ImageBitmap> {
  let p = cache.get(blob);
  if (!p) {
    p = decode(blob);
    p.catch(() => cache.delete(blob)); // a failure is not remembered: a retry tries again
    cache.set(blob, p);
  }
  return p;
}

async function decode(blob: Blob): Promise<ImageBitmap> {
  try {
    return await createImageBitmap(blob, {imageOrientation: 'from-image'});
  } catch {
    // Not decodable natively: HEIC (the usual case) or a broken file.
  }
  if (await isHeicData(blob)) {
    try {
      // csp build: no eval / no inline worker, so the page's Content-Security-Policy holds.
      const {heicTo} = await import('heic-to/csp');
      return await heicTo({blob, type: 'bitmap'});
    } catch (e) {
      console.warn('[decode] HEIC decoder failed', e);
    }
  }
  throw new UnreadablePhoto("This photo can't be opened. Please choose a JPEG, PNG or HEIC photo.");
}

/** HEIC/HEIF by the file's first bytes (the type and name can be empty or wrong). */
export async function isHeicData(blob: Blob): Promise<boolean> {
  const b = new Uint8Array(await blob.slice(4, 12).arrayBuffer());
  return /^ftyp(heic|heix|hevc|heim|heis|hevx|mif1|msf1)$/.test(String.fromCharCode(...b));
}

/**
 * A smaller copy for FACE DETECTION only (long side <= maxSide): the face model works on a
 * 256 px input anyway, and a 24 MP texture can exceed a phone GPU's limit. Positions measured
 * on it are multiplied by `scale` to get full-resolution pixels. The cut-out and the output
 * still read the full-resolution bitmap.
 */
export async function detectionCopy(src: ImageBitmap, maxSide: number): Promise<{image: ImageBitmap; scale: number}> {
  const s = Math.min(1, maxSide / Math.max(src.width, src.height));
  if (s === 1) return {image: src, scale: 1};
  const image = await createImageBitmap(src, {resizeWidth: Math.round(src.width * s), resizeHeight: Math.round(src.height * s), resizeQuality: 'high'});
  return {image, scale: 1 / s};
}

/** A JPEG to SHOW a photo the browser can't display (HEIC outside Safari). Display only: the
 *  original file is what gets processed or uploaded. */
export async function previewBlob(src: ImageBitmap, maxSide = 1600): Promise<Blob> {
  const s = Math.min(1, maxSide / Math.max(src.width, src.height));
  const c = document.createElement('canvas');
  c.width = Math.round(src.width * s);
  c.height = Math.round(src.height * s);
  c.getContext('2d')!.drawImage(src, 0, 0, c.width, c.height);
  return new Promise((ok, fail) => c.toBlob((b) => (b ? ok(b) : fail(new Error('preview failed'))), 'image/jpeg', 0.9));
}
