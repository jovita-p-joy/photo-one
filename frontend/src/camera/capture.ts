import {LIVE} from './config';

/** A photo ready for the next step (part 14 uploads it to POST /api/photos). */
export type Photo = {
  blob: Blob;
  /** Object URL for showing it on the page (revoke when the photo is dropped). */
  url: string;
  /** camera: the live guide's frame · native: the phone's own camera app (full-resolution
   *  still) · upload: a file chosen from the device. */
  source: 'camera' | 'native' | 'upload';
  name: string;
  /** Pixel size, when the browser could decode it (HEIC on Chrome/Windows: unknown). */
  width: number | null;
  height: number | null;
};

/**
 * Grab the current camera frame at the camera's FULL resolution (videoWidth x videoHeight, e.g.
 * 1920x1080), not the size it is shown at, and NOT mirrored: the preview is mirrored with CSS
 * only, so drawing the raw video gives the real, un-flipped picture.
 */
export async function captureFrame(video: HTMLVideoElement): Promise<Photo> {
  const w = video.videoWidth;
  const h = video.videoHeight;
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  canvas.getContext('2d')!.drawImage(video, 0, 0, w, h);
  const blob = await new Promise<Blob>((ok, fail) =>
    canvas.toBlob((b) => (b ? ok(b) : fail(new Error('capture failed'))), 'image/jpeg', LIVE.captureJpegQuality),
  );
  return {blob, url: URL.createObjectURL(blob), source: 'camera', name: 'camera.jpg', width: w, height: h};
}

/** HEIC/HEIF by type or name (some browsers give HEIC files an empty type). */
export function isHeic(file: File): boolean {
  return /image\/hei[cf]/i.test(file.type) || /\.hei[cf]$/i.test(file.name);
}

/** Wrap a chosen or native-camera file, untouched (no resize, no re-compression). Its size is
 *  read by decoding it; null if this browser can't show it (HEIC outside Safari). */
export async function photoFromFile(file: File, source: 'native' | 'upload' = 'upload'): Promise<Photo> {
  const url = URL.createObjectURL(file);
  const size = await new Promise<{w: number; h: number} | null>((ok) => {
    const img = new Image();
    img.onload = () => ok({w: img.naturalWidth, h: img.naturalHeight});
    img.onerror = () => ok(null);
    img.src = url;
  });
  return {blob: file, url, source, name: file.name || 'photo.jpg', width: size?.w ?? null, height: size?.h ?? null};
}
