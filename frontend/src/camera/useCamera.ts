import {useCallback, useEffect, useRef, useState} from 'react';

export type CameraError = 'insecure' | 'denied' | 'no-camera' | 'in-use' | 'unknown';
export type CameraState = {status: 'idle' | 'starting' | 'live'} | {status: 'error'; error: CameraError};

/** Plain-language text for each error (shown with an "Upload a photo instead" button). */
export const CAMERA_ERROR_TEXT: Record<CameraError, {title: string; body: string}> = {
  insecure: {
    title: 'The camera needs a secure link',
    body: 'Browsers only allow the camera on https:// pages. Open the https:// address of this page, or upload a photo instead.',
  },
  denied: {
    title: 'Camera access is blocked',
    body: 'Allow the camera and tap “Try again”. iPhone: tap “aA” in the address bar → Website Settings → Camera → Allow. Android Chrome: tap the icon left of the address → Permissions → Camera. Laptop: click the camera icon in the address bar.',
  },
  'no-camera': {title: 'No camera found', body: 'We could not find a camera on this device. You can upload a photo instead.'},
  'in-use': {title: 'The camera is busy', body: 'Another app or tab is using the camera. Close it and tap “Try again”, or upload a photo instead.'},
  unknown: {title: 'The camera did not start', body: 'Something went wrong starting the camera. Tap “Try again”, or upload a photo instead.'},
};

function toError(e: unknown): CameraError {
  const name = e instanceof DOMException ? e.name : '';
  if (name === 'NotAllowedError' || name === 'SecurityError') return 'denied';
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'no-camera';
  if (name === 'NotReadableError' || name === 'AbortError') return 'in-use';
  return 'unknown';
}

/**
 * Front camera into a <video>. `start()` must be called from a tap (iPhone Safari only plays
 * camera video after a user gesture, and it is the moment the permission prompt appears).
 */
export function useCamera() {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [state, setState] = useState<CameraState>({status: 'idle'});

  const stop = useCallback(() => {
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
    setState((s) => (s.status === 'error' ? s : {status: 'idle'}));
  }, []);

  const start = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia) {
      // Missing entirely on http:// pages other than localhost.
      setState({status: 'error', error: window.isSecureContext ? 'no-camera' : 'insecure'});
      return;
    }
    setState({status: 'starting'});
    let stream: MediaStream;
    try {
      // "ideal" = the browser picks the closest the camera supports; it never fails on these.
      // 1920x1080, turned to match the screen: a phone held upright reports its camera as
      // portrait, and asking it for a landscape shape makes Chrome crop the picture (to a square
      // in our tests) instead of using the full sensor.
      const portrait = window.innerHeight > window.innerWidth;
      stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {facingMode: 'user', width: {ideal: portrait ? 1080 : 1920}, height: {ideal: portrait ? 1920 : 1080}},
      });
    } catch (e) {
      // Some devices reject the facingMode/size combination; any camera is better than none.
      if (e instanceof DOMException && e.name === 'OverconstrainedError') {
        try {
          stream = await navigator.mediaDevices.getUserMedia({audio: false, video: true});
        } catch (e2) {
          setState({status: 'error', error: toError(e2)});
          return;
        }
      } else {
        setState({status: 'error', error: toError(e)});
        return;
      }
    }
    streamRef.current = stream;
    const video = videoRef.current;
    if (!video) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    video.srcObject = stream;
    try {
      await video.play(); // muted + playsInline (on the element) make this allowed on iOS
    } catch {
      // Autoplay refused (rare once permission is granted): the video still shows frames on iOS
      // when it is muted, and the next tap plays it.
    }
    setState({status: 'live'});
  }, []);

  // Free the camera when the page is left or hidden (iOS also stops it in the background).
  useEffect(() => {
    const onHide = () => document.visibilityState === 'hidden' && stop();
    document.addEventListener('visibilitychange', onHide);
    return () => {
      document.removeEventListener('visibilitychange', onHide);
      streamRef.current?.getTracks().forEach((t) => t.stop());
    };
  }, [stop]);

  return {videoRef, state, start, stop};
}
