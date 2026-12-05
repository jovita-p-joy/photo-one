/**
 * Sending the photo: POST /api/photos (multipart: order_id + file).
 * XMLHttpRequest, not fetch: only XHR reports upload progress, and on mobile data a
 * 5 MB photo can take a while, so the customer needs to see it moving.
 */
import {ApiError, parse} from './client';
import {MAX_UPLOAD_MB, MSG} from './messages';
import type {Upload} from './types';

/** Checked before uploading. The API checks again (magic bytes, size, pixels); this only saves a
 *  pointless upload and gives the message straight away. null = fine. */
export async function precheck(file: Blob): Promise<string | null> {
  if (file.size === 0) return MSG.emptyFile;
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) return MSG.tooBig;
  return (await sniff(file)) ? null : MSG.wrongType;
}

/** JPEG, PNG or HEIC/HEIF, by the file's first bytes (the type/extension can lie or be empty). */
async function sniff(file: Blob): Promise<boolean> {
  const b = new Uint8Array(await file.slice(0, 12).arrayBuffer());
  if (b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return true; // JPEG
  if (b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47) return true; // PNG
  const ascii = String.fromCharCode(...b.slice(4, 12));
  return /^ftyp(heic|heix|hevc|heim|heis|mif1|msf1)$/.test(ascii); // HEIC/HEIF container
}

export function uploadPhoto(orderId: string, file: Blob, name: string, onProgress: (fraction: number) => void, signal?: AbortSignal): Promise<Upload> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append('order_id', orderId);
    form.append('file', file, name);
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/photos');
    xhr.withCredentials = true;
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      try {
        resolve(parse<Upload>(xhr.status, xhr.getResponseHeader('content-type'), xhr.responseText));
      } catch (e) {
        reject(e);
      }
    };
    // onerror = no answer at all: connection dropped mid-upload, or the server is down.
    xhr.onerror = () => reject(new ApiError('offline', navigator.onLine === false ? MSG.noInternet : MSG.uploadLost));
    xhr.onabort = () => reject(new DOMException('aborted', 'AbortError'));
    signal?.addEventListener('abort', () => xhr.abort());
    xhr.send(form);
  });
}
