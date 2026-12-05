/**
 * Waiting for the worker: GET /api/photos/{id} until the job is done or failed.
 * Network trouble while waiting is expected on a phone (lift, Wi-Fi to 4G), so a lost
 * connection does not end the wait: it shows a note and keeps trying.
 */
import {api, ApiError} from './client';
import {MSG} from './messages';
import type {PhotoStatus} from './types';

export type PollNote = {connectionLost: boolean; jobStatus: string | null};

const GIVE_UP_MS = 4 * 60_000; // the worker allows 3 min per attempt; a bit more for the queue

export async function pollPhoto(photoId: string, onNote: (n: PollNote) => void, signal?: AbortSignal): Promise<PhotoStatus> {
  const start = Date.now();
  let delay = 800;
  for (;;) {
    try {
      const s = await api<PhotoStatus>(`/api/photos/${encodeURIComponent(photoId)}`, {signal});
      onNote({connectionLost: false, jobStatus: s.job?.status ?? null});
      if (s.job?.status === 'done' || s.job?.status === 'failed') return s;
    } catch (e) {
      // Only "no answer" is retried; a real answer (404 not yours, 401 session gone) is final.
      if (!(e instanceof ApiError) || e.kind !== 'offline') throw e;
      onNote({connectionLost: true, jobStatus: null});
    }
    if (Date.now() - start > GIVE_UP_MS) throw new ApiError('offline', MSG.pollTimeout);
    await sleep(delay, signal);
    delay = Math.min(delay * 1.4, 3000); // quick at first (most photos take a few seconds), then calmer
  }
}

export function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const t = setTimeout(resolve, ms);
    signal?.addEventListener('abort', () => {
      clearTimeout(t);
      reject(new DOMException('aborted', 'AbortError'));
    });
  });
}
