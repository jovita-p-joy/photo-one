/**
 * The check right after a photo is taken or chosen, on this device, before anything is sent:
 * the same face model and thresholds as the live guide (try/checks.ts stillChecks), so the
 * customer hears "your eyes look closed" or "part of your head is cut off" straight away and
 * can retake, instead of after the upload. The server's check is still the one that counts.
 *
 * Also: a HEIC photo that this browser can't show (Chrome on Android / Windows) gets a JPEG
 * preview made from the decoded photo. Display only: the original file is what is used.
 */
import {useEffect, useState} from 'react';
import {stillChecks} from '../try/checks';
import type {Photo} from './capture';
import {decodePhoto, detectionCopy, previewBlob} from './decode';
import type {FaceTracker} from './faceTracker';
import type {Check} from './liveChecks';
import type {GuideRules} from './rules';

/** Face detection gets a copy at most this big (same as the demo's TRY.detectMaxSidePx). */
const DETECT_MAX_SIDE = 2048;

export type QuickCheck =
  | {status: 'checking'}
  | {status: 'done'; checks: Check[]}
  /** Nothing to say: no face model on this device, or the photo couldn't be read here
   *  (the server will still check it). */
  | {status: 'skipped'};

export function useQuickCheck(
  photo: Photo | null,
  tracker: FaceTracker | null,
  rules: GuideRules | null,
  onPreview: (p: Photo, preview: {url: string; width: number; height: number}) => void,
): QuickCheck | null {
  const [state, setState] = useState<QuickCheck | null>(null);
  useEffect(() => {
    if (!photo) return setState(null);
    let alive = true;
    setState({status: 'checking'});
    (async () => {
      const bmp = await decodePhoto(photo.blob);
      if (alive && photo.width == null) {
        // The browser couldn't show it (HEIC): show the decoded copy instead.
        const url = URL.createObjectURL(await previewBlob(bmp));
        if (alive) onPreview(photo, {url, width: bmp.width, height: bmp.height});
        else URL.revokeObjectURL(url);
      }
      if (!tracker || !rules) return alive && setState({status: 'skipped'});
      const det = await detectionCopy(bmp, DETECT_MAX_SIDE);
      const {sample} = await tracker.detectImage(det.image);
      const checks = stillChecks(sample, det.image.width, det.image.height, rules); // before close(): a closed bitmap is 0 x 0
      if (det.image !== bmp) det.image.close();
      if (alive) setState({status: 'done', checks});
    })().catch((e) => {
      console.warn('[quick check]', e);
      if (alive) setState({status: 'skipped'});
    });
    return () => {
      alive = false;
    };
    // A new photo (blob) = a new check; the preview swap below keeps the same blob.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [photo?.blob, tracker, rules]);
  return state;
}
