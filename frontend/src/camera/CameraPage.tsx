import {useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode} from 'react';
import {api, errorText} from '../api/client';
import {pollPhoto} from '../api/poll';
import type {Order, PhotoStatus} from '../api/types';
import {precheck, uploadPhoto} from '../api/upload';
import {FlowHeader, FlowStepLine} from '../flow/FlowHeader';
import {readOrderId} from '../flow/order';
import {readSelection, selectionQuery} from '../flow/selection';
import {COUNTRIES} from '../start/documents';
import {captureFrame, isHeic, photoFromFile, type Photo} from './capture';
import {LIVE} from './config';
import {FaceTracker} from './faceTracker';
import {GuideOverlay} from './GuideOverlay';
import type {CaptureMode, View} from './liveChecks';
import {loadRules, type GuideRules} from './rules';
import {StudioBackdrop} from './studioBackdrop';
import {CAMERA_ERROR_TEXT, useCamera} from './useCamera';
import {IS_PHONE} from '../lib/device';
import {blocking} from '../try/checks';
import {useQuickCheck, type QuickCheck} from './useQuickCheck';
import {PhoneHandoff} from './PhoneHandoff';
import {useLiveGuide} from './useLiveGuide';

/** intro: the tips screen with the mode choice, before the "Start camera" tap · live: camera on · review: photo taken or uploaded ·
 *  checking: sending it (POST /api/photos) and waiting for the server's verdict */
type Phase = 'intro' | 'live' | 'review' | 'checking';

/** What "checking" is doing right now. */
type Send =
  | {stage: 'uploading'; progress: number}
  | {stage: 'checking'; connectionLost: boolean}
  | {stage: 'error'; message: string; retry: boolean}; // retry: false when the file itself is the problem

const selection = readSelection();
const orderId = readOrderId();
const retakeMode = new URLSearchParams(location.search).has('retake');

// The chosen capture mode is remembered for this visit (a retake from the check page reloads
// this page). Default: someone else takes it, the better photo.
const MODE_KEY = 'photoone.captureMode';
function readMode(): CaptureMode {
  try {
    return sessionStorage.getItem(MODE_KEY) === 'selfie' ? 'selfie' : 'helper';
  } catch {
    return 'helper';
  }
}
// "Studio preview" (background replaced live): on unless the customer switched it off.
const STUDIO_PREVIEW_KEY = 'photoone.studioPreview';
function readStudioPreview(): boolean {
  try {
    return sessionStorage.getItem(STUDIO_PREVIEW_KEY) !== 'off';
  } catch {
    return true;
  }
}
function saveStudioPreview(on: boolean) {
  try {
    sessionStorage.setItem(STUDIO_PREVIEW_KEY, on ? 'on' : 'off');
  } catch {
    // storage disabled: the choice lasts until the page is left
  }
}

/**
 * The browser-only demo (/try) reuses this page without an order or a server: it passes the
 * rules, a face tracker it keeps for the still photo, and what "Use this photo" does. Without
 * `demo` the page is the normal step 2 of the order flow.
 */
export type CameraDemo = {
  rules: GuideRules;
  /** Created (and closed) by the demo page; the camera page only uses it. */
  tracker: FaceTracker | null;
  trackerFailed: boolean;
  onUse: (photo: Photo) => void;
  onBack: () => void;
  /** Header above the page (the demo banner). */
  header: ReactNode;
  /** Extra line on the tips card (the demo's model download progress). */
  tipsExtra?: ReactNode;
};

function saveMode(mode: CaptureMode) {
  try {
    sessionStorage.setItem(MODE_KEY, mode);
  } catch {
    // storage disabled: the choice lasts until the page is left
  }
}

/**
 * Step 2 of the customer flow: guided camera (or upload).
 * The live guide runs entirely in the browser. "Use this photo" uploads it to the order and
 * waits for the server's check, then opens the check page (step 3).
 */
export function CameraPage({demo}: {demo?: CameraDemo} = {}) {
  const [phase, setPhase] = useState<Phase>('intro');
  const [rules, setRules] = useState<GuideRules | null | 'loading'>(demo ? demo.rules : selection ? 'loading' : null);
  const [ownTracker, setTracker] = useState<FaceTracker | null>(null);
  const [ownTrackerFailed, setTrackerFailed] = useState(false);
  const tracker = demo ? demo.tracker : ownTracker;
  const trackerFailed = demo ? demo.trackerFailed : ownTrackerFailed;
  const [photo, setPhoto] = useState<Photo | null>(null);
  const [frame, setFrame] = useState<{w: number; h: number} | null>(null);
  const [capturing, setCapturing] = useState(false);
  const [mode, setMode] = useState<CaptureMode>(readMode);
  const {videoRef, state: cam, facing, start, stop} = useCamera();
  // Mirror the preview only for a front camera (like a mirror). A camera that does not say which
  // way it faces (laptop webcam) is mirrored in selfie mode only.
  const mirrored = facing === 'user' || (facing === null && mode === 'selfie');
  const view = useMemo<View>(() => ({mode, mirrored, phone: IS_PHONE}), [mode, mirrored]);
  const fileRef = useRef<HTMLInputElement>(null);
  // Phones: the phone's own camera app (full-resolution still, the phone's own processing).
  const nativeRef = useRef<HTMLInputElement>(null);
  const reviewHeadingRef = useRef<HTMLHeadingElement>(null);
  const [send, setSend] = useState<Send | null>(null);
  const sendAbort = useRef<AbortController | null>(null);
  const orderRetakeReasons = useRetakeReasons();
  const retakeReasons = demo ? [] : orderRetakeReasons;
  const [studioPreview, setStudioPreview] = useState(readStudioPreview);

  // Rules (API or built-in) and the face model load in the background while the intro shows.
  useEffect(() => {
    if (demo || !selection) return;
    loadRules(selection.doc, selection.subject).then(setRules);
  }, []);
  useEffect(() => {
    if (demo) return; // the demo page owns its tracker
    let alive = true;
    let made: FaceTracker | null = null;
    FaceTracker.create()
      .then((t) => (alive ? setTracker((made = t)) : t.close()))
      .catch(() => alive && setTrackerFailed(true));
    return () => {
      alive = false;
      made?.close();
    };
  }, []);

  // Camera frame size: known once the video has its first frame; changes when a phone rotates.
  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    const update = () => v.videoWidth && setFrame((f) => (f?.w === v.videoWidth && f?.h === v.videoHeight ? f : {w: v.videoWidth, h: v.videoHeight}));
    v.addEventListener('loadedmetadata', update);
    v.addEventListener('resize', update);
    return () => {
      v.removeEventListener('loadedmetadata', update);
      v.removeEventListener('resize', update);
    };
  }, [videoRef]);

  const docRules = rules === 'loading' ? null : rules;
  // Checked on this device right after it is taken / chosen (useQuickCheck.ts).
  const quick = useQuickCheck(photo, tracker, docRules, (p, preview) =>
    setPhoto((cur) => (cur && cur.blob === p.blob ? {...cur, ...preview} : cur)),
  );
  const live = phase === 'live' && cam.status === 'live';
  // The colour the server will put behind the person (null: the real wall stays, no preview).
  const backdropColour = docRules?.background ?? null;
  const {canvasRef: backdropRef, backdrop} = useStudioBackdrop(videoRef, backdropColour, live && studioPreview);
  const backdropReady = backdrop != null;
  const showBackdrop = live && studioPreview && backdropReady;

  const takePhoto = useCallback(async () => {
    const v = videoRef.current;
    if (!v || !v.videoWidth || capturing) return;
    setCapturing(true);
    try {
      const p = await captureFrame(v);
      stop();
      setPhoto(p);
      setPhase('review');
    } finally {
      setCapturing(false);
    }
  }, [videoRef, stop, capturing]);

  const {ui, guide} = useLiveGuide({active: live, tracker, rules: docRules, videoRef, frame, view, onAutoCapture: takePhoto});

  // After a capture/upload, move focus to the review heading (screen readers land there).
  useEffect(() => {
    if (phase === 'review') reviewHeadingRef.current?.focus();
  }, [phase]);

  // Drop the old photo's object URL when it is replaced.
  useEffect(() => () => void (photo && URL.revokeObjectURL(photo.url)), [photo]);

  function startCamera() {
    setPhase('live');
    void start(mode);
  }
  function chooseMode(m: CaptureMode) {
    setMode(m);
    saveMode(m);
  }
  function retake() {
    sendAbort.current?.abort();
    setSend(null);
    setPhoto(null);
    if (photo?.source === 'upload' || photo?.source === 'native') {
      setPhase('intro'); // what shows if the file picker / camera app is cancelled
      (photo.source === 'native' ? nativeRef : fileRef).current?.click();
    } else startCamera();
  }
  async function onFile(file: File | undefined, source: 'native' | 'upload' = 'upload') {
    if (!file) return;
    stop();
    setSend(null);
    setPhoto(await photoFromFile(file, source));
    // Wrong type / too big / empty: say so straight away, not after "Use this photo".
    // (The demo processes it in the browser: only a picture it can decode matters there.)
    const problem = demo ? null : await precheck(file);
    if (problem) {
      setSend({stage: 'error', message: problem, retry: false});
      setPhase('checking');
    } else setPhase('review');
  }

  // "Use this photo": upload (with progress), then poll until the worker has checked it.
  async function sendPhoto() {
    if (demo && photo) return demo.onUse(photo);
    if (!photo || !orderId) return;
    setPhase('checking');
    const problem = await precheck(photo.blob);
    if (problem) return setSend({stage: 'error', message: problem, retry: false});
    const ctrl = new AbortController();
    sendAbort.current = ctrl;
    setSend({stage: 'uploading', progress: 0});
    try {
      const up = await uploadPhoto(orderId, photo.blob, photo.name, (f) => setSend({stage: 'uploading', progress: f}), ctrl.signal);
      setSend({stage: 'checking', connectionLost: false});
      const result = await pollPhoto(up.photo_id, (n) => setSend({stage: 'checking', connectionLost: n.connectionLost}), ctrl.signal);
      if (result.job?.status === 'failed') return setSend({stage: 'error', message: result.job.error ?? 'We could not check this photo. Please try again.', retry: true});
      location.href = `/check.html?order=${orderId}&photo=${up.photo_id}`;
    } catch (e) {
      if ((e as Error).name === 'AbortError') return;
      setSend({stage: 'error', message: errorText(e), retry: true});
    }
  }
  useEffect(() => () => sendAbort.current?.abort(), []);

  // ------------------------------------------------------------------ what the customer sees
  const instruction = !live
    ? null
    : trackerFailed || !tracker
      ? trackerFailed
        ? mode === 'helper'
          ? 'Line up the face with the oval and press the round button'
          : 'Line up your face with the oval and press the round button'
        : 'Getting the face guide ready…'
      : ui.countdown != null
        ? 'Hold still…'
        : (ui.instruction ?? 'Perfect — hold still');
  const announced = useAnnounce(phase === 'live' ? (ui.countdown != null ? 'Taking photo, hold still' : ui.hint ? `${instruction}. ${ui.hint}` : instruction) : null);

  if (!demo && (!selection || rules === null || !orderId)) {
    return (
      <Shell>
        <Panel className="mx-auto mt-6 max-w-[520px] p-6 text-center">
          <h1 className="display text-[34px] leading-[1.05]">Choose your document first</h1>
          <p className="mt-2 text-[14.5px] text-ink/60">
            {selection && rules === null ? `We don't know the document “${selection.doc}”.` : 'Pick the country and document your photo is for — we size and check it to those rules.'}
          </p>
          <a href="/start.html" className="mt-5 inline-flex h-12 items-center rounded-full bg-ink px-6 text-[15px] font-semibold text-bone">
            ← Choose a document
          </a>
        </Panel>
      </Shell>
    );
  }

  const docInfo = demo ? undefined : COUNTRIES.flatMap((c) => c.docs).find((d) => d.slug === selection?.doc);
  const docName = docRules?.name ?? docInfo?.name ?? selection?.doc ?? '';
  // Demo: buttons instead of links back to the start page (it is one page there).
  const back = demo ? {onClick: (e: React.MouseEvent) => (e.preventDefault(), demo.onBack())} : {};
  // Demo studio mode: a studio portrait, not this document's photo (no passport size or tips).
  const studioMode = Boolean(docRules?.studio);
  const uploadButton = (cls = '') => (
    <button type="button" onClick={() => fileRef.current?.click()} className={`min-h-12 rounded-full px-5 text-[14.5px] font-semibold ${cls}`}>
      Upload a photo instead
    </button>
  );

  return (
    <Shell header={demo?.header}>
      {/* Hidden file input shared by every "upload" button. accept includes HEIC (iPhone). */}
      <input
        ref={fileRef}
        type="file"
        accept="image/*,.heic,.heif"
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          void onFile(e.target.files?.[0]);
          e.target.value = ''; // so choosing the same file again still fires
        }}
      />
      {/* The phone's camera app: `capture` opens the camera instead of the gallery (front for a
          selfie, back when someone else takes it). The file comes back untouched, full size. */}
      <input
        ref={nativeRef}
        type="file"
        accept="image/*"
        capture={mode === 'helper' ? 'environment' : 'user'}
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          void onFile(e.target.files?.[0], 'native');
          e.target.value = '';
        }}
      />
      {/* Screen readers: the current instruction, announced once it has settled. */}
      <p className="sr-only" aria-live="polite" aria-atomic>
        {announced}
      </p>

      <div className="flex min-h-0 flex-1 flex-col gap-3 lg:grid lg:grid-cols-[minmax(0,1fr)_330px] lg:gap-6 short-landscape:flex-row">
        {/* ---------------- stage: camera / review / checking ---------------- */}
        <section className="flex min-h-0 flex-1 flex-col short-landscape:flex-row short-landscape:gap-3" aria-label="Camera">
          <div className="mb-2 flex items-baseline justify-between gap-3 short-landscape:hidden">
            {demo ? <span /> : <FlowStepLine current={1} className="shrink-0 whitespace-nowrap" />}
            <p className="min-w-0 truncate text-[13px] font-medium text-ink/70 lg:hidden">{docName}</p>
          </div>
          {retakeReasons.length > 0 && (phase === 'intro' || phase === 'live') && <RetakeBanner reasons={retakeReasons} />}

          <FitBox
            aspect={phase === 'review' || phase === 'checking' ? photoAspect(photo) : frame ? frame.w / frame.h : 3 / 4}
            // Before the camera shows a picture (intro, starting, errors) the panel uses all the
            // space, so the cards in it are never squeezed into the camera's shape.
            fill={!(live || phase === 'review' || phase === 'checking')}
            dark={phase !== 'intro'}
          >
              {/* Video and guide are mirrored (front camera) and zoomed (helper mode: the face is
                  small at 1.5 m) together, so they always line up. Only the preview changes: the
                  photo is the camera's whole frame. */}
              <div className="absolute inset-0" style={{transform: previewTransform(mirrored, live ? (guide?.previewZoom ?? 1) : 1)}}>
                {/* The video is always in the page (the camera needs the element before it starts). */}
                <video ref={videoRef} playsInline muted autoPlay className={`absolute inset-0 h-full w-full rounded-[14px] bg-ink object-cover ${live ? '' : 'invisible'}`} />
                {/* Studio preview: the same frame with the background replaced, drawn over the
                    video (transparent until the first mask). The photo is still taken from the video. */}
                {backdropColour && <canvas ref={backdropRef} className={`absolute inset-0 h-full w-full rounded-[14px] ${showBackdrop ? '' : 'hidden'}`} aria-hidden />}
                {live && guide && <GuideOverlay guide={guide} tone={ui.ready ? 'ready' : 'neutral'} />}
              </div>
              {live && (
                <>
                  {/* The one instruction, and under it a light hint that does not stop the photo. */}
                  <div className="absolute top-3 left-1/2 flex w-max max-w-[92%] -translate-x-1/2 flex-col items-center gap-1.5" aria-hidden>
                    <p
                      className={`rounded-full px-4 py-2 text-center text-[15px] leading-snug font-semibold shadow-lg backdrop-blur-md transition-colors sm:text-[17px] ${
                        ui.ready ? 'bg-paraiba text-ink' : 'bg-bone/90 text-ink'
                      }`}
                    >
                      {instruction}
                    </p>
                    {ui.hint && ui.countdown == null && (
                      <p className="rounded-[14px] bg-amber-50/95 px-3.5 py-1.5 text-center text-[13px] leading-snug font-semibold text-amber-950 shadow-lg">
                        <span className="mr-1.5">{ui.hintId === 'resolution' ? '↔' : '☀'}</span>
                        {ui.hint}
                      </p>
                    )}
                  </div>
                  {ui.countdown != null && guide && (
                    <span
                      key={ui.countdown}
                      className="display bump absolute text-[min(26vw,140px)] text-white drop-shadow-[0_2px_12px_rgb(0_0_0/0.45)]"
                      // The oval's centre on screen, after the preview zoom (around the frame's centre).
                      style={{left: '50%', top: `${50 + (guide.oval.cy / guide.frameH - 0.5) * guide.previewZoom * 100}%`, translate: '-50% -50%'}}
                      aria-hidden
                    >
                      {ui.countdown}
                    </span>
                  )}
                  {docRules?.source === 'builtin' && !demo && (
                    <p className={`absolute left-2 rounded-full bg-ink/60 px-2.5 py-1 text-[11px] text-bone/85 ${backdropColour ? 'bottom-14' : 'bottom-2'}`}>Using built-in rules (server offline)</p>
                  )}
                  {backdropColour && (
                    <StudioToggle
                      on={studioPreview}
                      loading={studioPreview && !backdropReady}
                      onChange={(on) => {
                        setStudioPreview(on);
                        saveStudioPreview(on);
                      }}
                    />
                  )}
                  {cam.status === 'live' && <DebugPanel checks={ui.checks} info={`${view.mode}${mirrored ? ' mirrored' : ''} · ${frame ? `${frame.w}x${frame.h}` : '?'} · zoom ${guide?.previewZoom.toFixed(2) ?? '-'}${showBackdrop && backdrop ? ` · seg ${backdrop.stats.ms.toFixed(0)} ms every ${backdrop.stats.interval.toFixed(0)} ms` : ''}`} />}
                </>
              )}

              {phase === 'live' && cam.status === 'starting' && <Centered>Starting the camera…</Centered>}

              {phase === 'intro' && (
                <Centered>
                  <TipsCard
                    docName={docName}
                    tips={studioMode ? [] : (docRules?.tips ?? [])}
                    mode={mode}
                    onMode={chooseMode}
                    onStart={startCamera}
                    phone={IS_PHONE}
                    onNative={() => nativeRef.current?.click()}
                    // Large screens have it in the side panel (always in view); smaller ones here.
                    handoff={IS_PHONE ? undefined : <div className="lg:hidden"><PhoneHandoff selection={selection} target={demo ? 'camera' : 'start'} /></div>}
                    upload={uploadButton('text-ink/70 underline-offset-4 hover:underline')}
                    extra={demo?.tipsExtra}
                    note={
                      demo
                        ? 'Everything runs on this device — your photo is never uploaded.'
                        : 'Your camera is used only on this page; nothing is sent until you choose a photo.'
                    }
                  />
                </Centered>
              )}

              {(phase === 'live' || phase === 'intro') && cam.status === 'error' && (
                <Centered>
                  <div className="max-w-[420px] rounded-[18px] bg-bone p-5 text-center text-ink shadow-xl" role="alert">
                    <h2 className="display text-[28px] leading-[1.05]">{CAMERA_ERROR_TEXT[cam.error].title}</h2>
                    <p className="mt-2 text-[14px] leading-[1.5] text-ink/65">{CAMERA_ERROR_TEXT[cam.error].body}</p>
                    <div className="mt-4 flex flex-wrap justify-center gap-2">
                      {cam.error !== 'insecure' && cam.error !== 'no-camera' && (
                        <button type="button" onClick={startCamera} className="min-h-12 rounded-full bg-ink px-5 text-[14.5px] font-semibold text-bone">
                          Try again
                        </button>
                      )}
                      {uploadButton('bg-paraiba text-ink')}
                    </div>
                  </div>
                </Centered>
              )}

              {/* Camera stopped because the page was hidden (phone locked, app switched). */}
              {phase === 'live' && cam.status === 'idle' && (
                <Centered>
                  <button type="button" onClick={startCamera} className="min-h-12 rounded-full bg-bone px-6 text-[15px] font-semibold text-ink shadow-xl">
                    Resume camera
                  </button>
                </Centered>
              )}

              {(phase === 'review' || phase === 'checking') && photo && <PhotoView photo={photo} dim={phase === 'checking' && send?.stage !== 'error'} />}
              {phase === 'checking' && send && send.stage !== 'error' && (
                <Centered>
                  <SendStatus send={send} />
                </Centered>
              )}
          </FitBox>

          {/* ---------------- controls: under the stage, or beside it on a phone in landscape ---------------- */}
          <div className="short-landscape:flex short-landscape:w-[190px] short-landscape:shrink-0 short-landscape:flex-col short-landscape:justify-center">
            <a href="/start.html" {...back} className="hidden min-h-11 items-center text-[13.5px] font-medium text-ink/60 short-landscape:inline-flex">
              ← Back
            </a>
            <Controls
            phase={phase}
            live={live}
            canShoot={live && !capturing && Boolean(frame)}
            onShoot={() => void takePhoto()}
            onRetake={retake}
            onUse={() => void sendPhoto()}
            send={send}
            photo={photo}
            quick={quick}
            demo={Boolean(demo)}
            upload={uploadButton('text-ink/70 underline underline-offset-4')}
            reviewHeadingRef={reviewHeadingRef}
            />
          </div>
        </section>

        {/* ---------------- side panel: document + tips (laptop; below on phones) ---------------- */}
        <aside className="flex flex-col gap-3 max-lg:hidden">
          <Panel className="p-5">
            <p className="text-[11.5px] font-semibold tracking-[0.08em] text-paraiba-deep uppercase">Your photo</p>
            <p className="display mt-1 text-[26px] leading-tight">{docName}</p>
            {(docInfo || demo) && (
              <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[13.5px]">
                <dt className="text-ink/50">Size</dt>
                <dd className="text-right">{studioMode ? 'Portrait 3:4' : docInfo?.size}</dd>
                <dt className="text-ink/50">Background</dt>
                <dd className="text-right">{studioMode ? 'White' : docInfo?.background}</dd>
              </dl>
            )}
            <a href={selection ? `/start.html?${selectionQuery(selection)}` : '/start.html'} {...back} className="mt-3 inline-flex min-h-11 items-center text-[13.5px] font-medium text-ink/60 hover:text-ink">
              Change document
            </a>
          </Panel>
          <Panel className="p-5">
            <p className="text-[11.5px] font-semibold tracking-[0.08em] text-ink/45 uppercase">
              {studioMode ? 'For a great portrait' : 'For a photo that passes'}
            </p>
            <Tips tips={studioMode ? [] : (docRules?.tips ?? [])} mode={mode} studio={studioMode} />
          </Panel>
          {phase !== 'checking' && uploadButton('border border-ink/15 bg-bone/70 text-ink hover:border-ink/30')}
          {/* Laptop: the way to the phone's better camera, before and while the webcam runs. */}
          {!IS_PHONE && (phase === 'intro' || phase === 'live') && <PhoneHandoff selection={selection} target={demo ? 'camera' : 'start'} />}
        </aside>
      </div>
    </Shell>
  );
}

// ------------------------------------------------------------------ pieces

/**
 * Runs the studio backdrop on the video while `active`. The segmenter loads once, in the
 * background, only for documents whose background the server replaces. backdrop = null until
 * it has loaded (the canvas then shows; before that the plain video does).
 */
function useStudioBackdrop(videoRef: React.RefObject<HTMLVideoElement | null>, colour: string | null, active: boolean) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [backdrop, setBackdrop] = useState<StudioBackdrop | null>(null);
  const wanted = colour != null;
  useEffect(() => {
    if (!wanted) return;
    let alive = true;
    let made: StudioBackdrop | null = null;
    StudioBackdrop.create()
      .then((b) => (alive ? setBackdrop((made = b)) : b.close()))
      .catch(() => undefined); // no preview then: the camera works without it
    return () => {
      alive = false;
      made?.close();
    };
  }, [wanted]);
  useEffect(() => {
    const v = videoRef.current;
    const c = canvasRef.current;
    if (!active || !backdrop || !colour || !v || !c) return;
    backdrop.start(v, c, colour);
    return () => backdrop.stop();
  }, [active, backdrop, colour, videoRef]);
  return {canvasRef, backdrop};
}

/** On/off switch for the live studio preview, on the camera view. */
function StudioToggle({on, loading, onChange}: {on: boolean; loading: boolean; onChange: (on: boolean) => void}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      onClick={() => onChange(!on)}
      className="absolute bottom-2 left-2 flex min-h-11 items-center gap-2 rounded-full bg-ink/70 py-1.5 pr-3.5 pl-2 text-[13px] font-semibold text-bone shadow-lg backdrop-blur-md"
    >
      <span className={`relative h-6 w-10 rounded-full transition-colors ${on ? 'bg-paraiba' : 'bg-bone/30'}`} aria-hidden>
        <span className={`absolute top-0.5 size-5 rounded-full bg-white shadow transition-[left] ${on ? 'left-[18px]' : 'left-0.5'}`} />
      </span>
      Studio preview{loading ? '…' : ''}
    </button>
  );
}

/** Page frame: header + a main area exactly one screen high (the camera never scrolls away). */
function Shell({children, header}: {children: ReactNode; header?: ReactNode}) {
  return (
    <div className="flex h-svh flex-col bg-canvas text-ink">
      <div className="short-landscape:hidden">{header ?? <FlowHeader current={1} backHref="/start.html" backLabel="← Back" />}</div>
      <main className="mx-auto flex min-h-0 w-full max-w-[1240px] flex-1 flex-col px-3 pt-3 pb-3 sm:px-5 md:px-8 md:pt-5 md:pb-6 short-landscape:pt-2 short-landscape:pb-2">
        {children}
      </main>
    </div>
  );
}

/** White glass panel, same family as the start page's cards. */
function Panel({children, className = '', style}: {children: ReactNode; className?: string; style?: React.CSSProperties}) {
  return (
    <div className={`rounded-[22px] border border-white/70 bg-bone/70 shadow-[0_10px_40px_-20px_rgb(14_23_38/0.35)] backdrop-blur-xl ${className}`} style={style}>
      {children}
    </div>
  );
}

function Centered({children}: {children: ReactNode}) {
  // flex + m-auto (not grid centring): when the content is taller than the box (a phone held
  // sideways) it scrolls from its top instead of being cut off above.
  return (
    <div className="absolute inset-0 flex overflow-auto p-3 text-[15px] font-medium text-bone">
      <div className="m-auto">{children}</div>
    </div>
  );
}

/**
 * A box with the given aspect ratio, as large as fits in its parent (like object-fit: contain).
 * Measured in JS: CSS aspect-ratio alone cannot shrink to fit both width AND height.
 * The camera video inside uses the frame's own aspect, so what you see is exactly what is
 * captured and the guide lines up with it.
 */
function FitBox({aspect, fill, dark, children}: {aspect: number; fill: boolean; dark: boolean; children: ReactNode}) {
  const outer = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<{w: number; h: number} | null>(null);
  useLayoutEffect(() => {
    const el = outer.current!;
    const fit = () => {
      // Room left inside the glass panel's padding and border (EDGE on each side).
      const W = el.clientWidth - 2 * EDGE;
      const H = el.clientHeight - 2 * EDGE;
      const w = Math.max(0, Math.min(W, H * aspect));
      setSize({w: Math.floor(w), h: Math.floor(w / aspect)});
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [aspect]);
  // The glass panel hugs the picture (no empty bands around a landscape video on a phone).
  const box = fill || !size ? {width: '100%', height: '100%'} : {width: size.w + 2 * EDGE, height: size.h + 2 * EDGE};
  return (
    <div ref={outer} className="relative grid min-h-[240px] flex-1 place-items-center">
      <Panel className="relative max-h-full max-w-full" style={{...box, padding: PAD}}>
        <div className={`relative h-full w-full overflow-hidden rounded-[14px] ${dark ? 'bg-ink/90' : ''}`}>{children}</div>
      </Panel>
    </div>
  );
}
const PAD = 8;
const EDGE = PAD + 1; // padding + the panel's 1 px border

function photoAspect(photo: Photo | null): number {
  return photo?.width && photo.height ? photo.width / photo.height : 3 / 4;
}

function PhotoView({photo, dim}: {photo: Photo; dim: boolean}) {
  const [broken, setBroken] = useState(false);
  if (broken || (photo.width == null && isHeicName(photo.name))) {
    // HEIC on a browser that cannot show it (e.g. Chrome on Windows). The server reads HEIC.
    return (
      <div className="absolute inset-0 grid place-items-center p-6 text-center text-bone">
        <div>
          <p className="display text-[30px]">{photo.name}</p>
          <p className="mt-2 text-[14px] text-bone/70">
            {isHeicName(photo.name)
              ? `${(photo.blob.size / 1e6).toFixed(1)} MB · HEIC photo — preview isn't available in this browser; we'll check it on our server.`
              : "This file can't be shown as a photo."}
          </p>
        </div>
      </div>
    );
  }
  return (
    <img
      src={photo.url}
      alt={photo.source === 'upload' ? 'The photo you chose' : 'The photo you just took'}
      onError={() => setBroken(true)}
      className={`absolute inset-0 h-full w-full object-contain transition-opacity ${dim ? 'opacity-50' : ''}`}
    />
  );
}
const isHeicName = (name: string) => isHeic({name, type: ''} as File);

/** Preview transform: mirror (front camera) and zoom around the centre (helper mode). */
function previewTransform(mirrored: boolean, zoom: number): string | undefined {
  if (!mirrored && zoom === 1) return undefined;
  return `scale(${mirrored ? -zoom : zoom}, ${zoom})`;
}

/** What makes or breaks the photo, shown before the camera opens. The distance tip depends on
 *  who takes it (added in TipsCard). */
const TIPS: {icon: string; title: string; body: string}[] = [
  {icon: '☀', title: 'Face a window', body: 'daylight on the face, never a window or lamp behind.'},
  {icon: '↔', title: 'Camera at eye level', body: 'straight in front of the face, not from below.'},
  {icon: '▢', title: 'Plain, light wall', body: 'no pattern, no shadows, nothing behind the head.'},
  {icon: '◡', title: 'No glasses, neutral face', body: 'mouth closed, eyes open, look into the lens.'},
];

function TipsCard(props: {
  docName: string;
  tips: string[];
  mode: CaptureMode;
  onMode: (m: CaptureMode) => void;
  /** The live guide ("Guided camera"). */
  onStart: () => void;
  /** Phone: "Take photo" opens the phone's own camera app (the default there). */
  phone: boolean;
  onNative: () => void;
  upload: ReactNode;
  note: string;
  extra?: ReactNode;
  /** Laptop: "Continue on your phone" (QR code). */
  handoff?: ReactNode;
}) {
  const {docName, tips, mode, onMode, onStart, phone, onNative, upload, note, extra, handoff} = props;
  const distanceTip =
    mode === 'helper'
      ? {icon: '⇆', title: 'Someone else holds the phone', body: 'about 1.5 m away (two steps), at eye level.'}
      : phone
        ? {icon: '⇆', title: "Arm's length", body: 'hold the phone straight out in front of you; head and shoulders in view.'}
        : {icon: '⇆', title: "Arm's length from the screen", body: 'head and shoulders in view.'};
  return (
    // Phone held sideways: tips on the left, the choice and the buttons on the right.
    <div className="w-full max-w-[460px] rounded-[20px] bg-bone p-4 text-ink shadow-xl sm:p-6 short-landscape:grid short-landscape:max-w-[720px] short-landscape:grid-cols-2 short-landscape:gap-5 short-landscape:p-4">
      <div>
        <h1 className="display text-[clamp(28px,7vw,38px)] leading-[1.02]">
          Before you <em className="text-paraiba-deep">start</em>
        </h1>
        <p className="mt-1 text-[13.5px] text-ink/60 short:text-[12.5px] short-landscape:hidden">For your {docName}. Thirty seconds of setup saves a retake.</p>

        <ul className="mt-3 grid gap-2 short:mt-2 short:gap-1.5">
          {[TIPS[0], TIPS[1], distanceTip, TIPS[2], TIPS[3]].map((t) => (
            <li key={t.icon} className="flex items-start gap-3">
              <span className="grid size-8 shrink-0 place-items-center rounded-full bg-paraiba/20 text-[15px] text-paraiba-deep short:size-6 short:text-[12px]" aria-hidden>
                {t.icon}
              </span>
              <span className="min-w-0 self-center text-[13.5px] leading-[1.35]">
                <span className="font-semibold">{t.title}</span>
                {/* Short screens: the titles alone, so the buttons stay in view. */}
                <span className="text-ink/60 short:hidden"> — {t.body}</span>
              </span>
            </li>
          ))}
        </ul>
        {tips.length > 0 && (
          <ul className="mt-2.5 space-y-1 border-t border-ink/10 pt-2.5 text-[12.5px] leading-[1.4] text-ink/60 short:hidden">
            {tips.slice(0, 2).map((t) => (
              <li key={t} className="flex gap-2">
                <span className="text-paraiba" aria-hidden>✓</span>
                {t}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="short-landscape:flex short-landscape:flex-col short-landscape:justify-center">
        {/* Who takes the photo: decides the camera (back / front) and how the guide talks. */}
        <fieldset className="mt-3.5 short:mt-2.5 short-landscape:mt-0">
          <legend className="text-[12px] font-semibold tracking-[0.06em] text-ink/50 uppercase">Who takes the photo?</legend>
          <div className="mt-1.5 grid grid-cols-2 gap-2">
            <ModeOption checked={mode === 'helper'} onChange={() => onMode('helper')} title="Someone else" note="Back camera · Recommended" />
            <ModeOption checked={mode === 'selfie'} onChange={() => onMode('selfie')} title="Selfie" note="Front camera" />
          </div>
        </fieldset>

        {phone ? (
          <>
            {/* The phone's own camera: full resolution and the phone's own processing, so a
                sharper, cleaner photo than a frame of the live video. Checked right after. */}
            <button type="button" onClick={onNative} className="mt-3.5 h-14 w-full short:mt-2.5 short:h-12 rounded-full bg-ink text-[16px] font-semibold text-bone transition-colors hover:bg-ink-3">
              Take photo
            </button>
            <button type="button" onClick={onStart} className="mt-2 h-12 w-full rounded-full border border-ink/15 bg-white/60 text-[15px] font-semibold text-ink hover:border-ink/35">
              Guided camera <span className="font-normal text-ink/55">· live face guide</span>
            </button>
          </>
        ) : (
          <button type="button" onClick={onStart} className="mt-3.5 h-14 w-full short:mt-2.5 short:h-12 rounded-full bg-ink text-[16px] font-semibold text-bone transition-colors hover:bg-ink-3">
            Start camera
          </button>
        )}
        <div className="mt-1 text-center">{upload}</div>
        <p className="text-center text-[11.5px] text-ink/45 short:hidden">{note}</p>
        {extra}
        {handoff}
      </div>
    </div>
  );
}

function ModeOption({checked, onChange, title, note}: {checked: boolean; onChange: () => void; title: string; note: string}) {
  return (
    <label
      className={`flex min-h-14 cursor-pointer flex-col justify-center rounded-[14px] border px-3 py-2 transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-paraiba ${
        checked ? 'border-ink bg-ink text-bone' : 'border-ink/15 bg-white/60 text-ink hover:border-ink/35'
      }`}
    >
      <input type="radio" name="capture-mode" className="sr-only" checked={checked} onChange={onChange} />
      <span className="text-[14.5px] leading-tight font-semibold">{title}</span>
      <span className={`text-[11.5px] leading-tight ${checked ? 'text-bone/70' : 'text-ink/55'}`}>{note}</span>
    </label>
  );
}

function Tips({tips, mode, studio = false}: {tips: string[]; mode: CaptureMode; studio?: boolean}) {
  const all = studio
    ? [
        'Face a window — no window or lamp behind you',
        'Sit as you normally do: head and upper chest in the frame',
        'Camera at eye level, look straight at it',
        'Any background — it becomes white',
      ]
    : [
        'Face a window — no window or lamp behind you',
        'Plain, light wall behind you',
        'No glasses; neutral face, mouth closed',
        mode === 'helper' ? 'Helper about 1.5 m away, phone at eye level' : 'Phone at eye level, an arm’s length away',
        ...tips,
      ];
  return (
    <ul className="mt-2 space-y-1.5">
      {all.slice(0, 6).map((t) => (
        <li key={t} className="flex gap-2 text-[13px] leading-[1.4] text-ink/75">
          <span className="text-paraiba" aria-hidden>✓</span>
          {t}
        </li>
      ))}
    </ul>
  );
}

function Controls(props: {
  phase: Phase;
  live: boolean;
  canShoot: boolean;
  onShoot: () => void;
  onRetake: () => void;
  onUse: () => void;
  send: Send | null;
  photo: Photo | null;
  quick: QuickCheck | null;
  demo: boolean;
  upload: ReactNode;
  reviewHeadingRef: React.RefObject<HTMLHeadingElement | null>;
}) {
  const {phase, live, canShoot, onShoot, onRetake, onUse, send, photo, quick, demo, upload, reviewHeadingRef} = props;
  if (phase === 'review' && photo) {
    const checks = quick?.status === 'done' ? quick.checks : [];
    const stops = blocking(checks);
    const hints = checks.filter((c) => !c.passed && c.level === 'warn');
    const retakeLabel = photo.source === 'upload' ? 'Choose another' : 'Retake';
    const heading =
      quick?.status === 'checking'
        ? 'Checking your photo…'
        : stops.length
          ? 'Let’s take it again'
          : quick?.status === 'done'
            ? hints.length
              ? 'Looks usable — a tip for a better one'
              : 'Looks good'
            : 'Is your whole face clear and sharp?';
    return (
      <div className="mt-3 flex flex-col items-center gap-2 short-landscape:mt-2">
        <h2 ref={reviewHeadingRef} tabIndex={-1} className="text-[15px] font-semibold outline-none" aria-live="polite">
          {heading}
        </h2>
        {(stops.length > 0 || hints.length > 0) && (
          // The reasons, in plain words: what was wrong and what to do next time.
          <ul
            className={`w-full max-w-[460px] space-y-1 rounded-[14px] border px-4 py-2.5 text-[14px] leading-[1.45] ${
              stops.length ? 'border-red-200 bg-red-50 text-red-950' : 'border-amber-300/70 bg-amber-50 text-amber-950'
            }`}
          >
            {[...stops, ...hints].map((c) => (
              <li key={c.id} className="flex gap-2">
                <span aria-hidden>{c.level === 'warn' ? '!' : '✗'}</span>
                {c.message_for_user}
              </li>
            ))}
          </ul>
        )}
        <div className="flex w-full max-w-[460px] gap-2 short-landscape:flex-col">
          <button
            type="button"
            onClick={onRetake}
            className={`min-h-13 flex-1 rounded-full text-[15px] font-semibold ${stops.length ? 'bg-paraiba text-ink hover:bg-pool' : 'border border-ink/15 bg-bone/80 hover:border-ink/30'}`}
          >
            {retakeLabel}
          </button>
          {/* A blocking problem: retake is the main action. The full site still lets the
              customer send it (the server's check is the one that counts); the demo can't
              make a photo from it anyway. */}
          {!(stops.length && demo) && (
            <button
              type="button"
              onClick={onUse}
              disabled={quick?.status === 'checking'}
              className={`min-h-13 flex-1 rounded-full text-[15px] font-semibold disabled:opacity-50 ${stops.length ? 'border border-ink/15 bg-bone/80 text-ink/70 hover:border-ink/30' : 'bg-paraiba text-ink hover:bg-pool'}`}
            >
              {stops.length ? 'Send it anyway' : 'Use this photo'}
            </button>
          )}
        </div>
      </div>
    );
  }
  if (phase === 'checking' && send?.stage === 'error' && photo) {
    // Something went wrong sending or checking: say what, and offer both ways forward.
    return (
      <div className="mt-3 flex flex-col items-center gap-2 short-landscape:mt-2">
        <p role="alert" className="max-w-[460px] rounded-[14px] border border-amber-300/70 bg-amber-50 px-4 py-2.5 text-center text-[14px] leading-[1.45] text-amber-950">
          {send.message}
        </p>
        <div className="flex w-full max-w-[460px] gap-2 short-landscape:flex-col">
          <button type="button" onClick={onRetake} className="min-h-13 flex-1 rounded-full border border-ink/15 bg-bone/80 text-[15px] font-semibold hover:border-ink/30">
            {photo.source === 'upload' ? 'Choose another' : 'Retake'}
          </button>
          {send.retry && (
            <button type="button" onClick={onUse} className="min-h-13 flex-1 rounded-full bg-paraiba text-[15px] font-semibold text-ink hover:bg-pool">
              Try again
            </button>
          )}
        </div>
      </div>
    );
  }
  if (phase === 'checking') {
    return <p className="mt-3 text-center text-[13px] text-ink/55">Please keep this page open — it only takes a few seconds.</p>;
  }
  // No shutter while the camera is off (error / paused): the card on the stage says what to do.
  if (phase !== 'live' || !live) return null;
  return (
    <div className="mt-2 flex flex-col items-center gap-1 short-landscape:gap-3">
      <button
        type="button"
        onClick={onShoot}
        disabled={!canShoot}
        aria-label="Take photo now"
        className="grid size-[72px] place-items-center rounded-full border-4 border-ink/80 bg-bone shadow-lg transition-transform active:scale-95 disabled:opacity-40"
      >
        <span className={`size-[54px] rounded-full ${live ? 'bg-ink' : 'bg-ink/40'}`} />
      </button>
      {/* Laptops have this button in the side panel */}
      <div className="lg:hidden">{upload}</div>
    </div>
  );
}

/** ?debug=1: the live check values, for tuning thresholds in config.ts on a real phone. */
function DebugPanel({checks, info}: {checks: ReturnType<typeof useLiveGuide>['ui']['checks']; info: string}) {
  if (!new URLSearchParams(location.search).has('debug')) return null;
  return (
    <pre className="absolute right-2 bottom-2 max-w-[60%] overflow-hidden rounded-lg bg-ink/75 p-2 text-[10px] leading-tight text-bone">
      {checks.map((c) => `${c.passed ? '✓' : '✗'} ${c.id} ${c.value ?? ''} / ${JSON.stringify(c.threshold)}`).join('\n') || 'no data'}
      {`\n${info} · interval ${LIVE.detectIntervalMs} ms`}
    </pre>
  );
}

/** The text for the aria-live region: an instruction is announced only once it has stayed the
 *  same for a moment, so a screen reader is not flooded while the person moves. */
function useAnnounce(text: string | null): string {
  const [said, setSaid] = useState('');
  useEffect(() => {
    if (!text) return;
    const t = setTimeout(() => setSaid(text), LIVE.announceDelayMs);
    return () => clearTimeout(t);
  }, [text]);
  return said;
}

/** Upload progress bar, then "Checking…" (with a note if the connection dropped while waiting). */
function SendStatus({send}: {send: Exclude<Send, {stage: 'error'}>}) {
  if (send.stage === 'uploading') {
    const pct = Math.round(send.progress * 100);
    return (
      <div className="w-[min(300px,80vw)] rounded-[18px] bg-bone px-5 py-4 text-ink shadow-xl" role="status">
        <p className="text-[16px] font-semibold">Sending your photo… {pct}%</p>
        <div className="mt-2.5 h-2 overflow-hidden rounded-full bg-ink/10" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="Upload progress">
          <div className="h-full rounded-full bg-paraiba transition-[width] duration-200" style={{width: `${pct}%`}} />
        </div>
      </div>
    );
  }
  return (
    <div className="max-w-[320px] rounded-[18px] bg-bone px-5 py-3 text-ink shadow-xl" role="status">
      <p className="flex items-center gap-3 text-[16px] font-semibold">
        <span className="size-5 shrink-0 animate-spin rounded-full border-[3px] border-paraiba border-t-transparent motion-reduce:animate-none" aria-hidden />
        Checking your photo…
      </p>
      {send.connectionLost && <p className="mt-1.5 text-[13px] leading-[1.4] text-amber-800">Connection lost — still trying to reach our server…</p>}
    </div>
  );
}

/** ?retake=1 (from the check page): why the last photo failed, shown above the camera. */
function useRetakeReasons(): string[] {
  const [reasons, setReasons] = useState<string[]>([]);
  useEffect(() => {
    if (!retakeMode || !orderId) return;
    api<Order>(`/api/orders/${orderId}`)
      .then((o) => (o.latest_photo_id ? api<PhotoStatus>(`/api/photos/${o.latest_photo_id}`) : null))
      .then((p) => setReasons((p?.report?.messages ?? []).filter((m) => m.level === 'fail').map((m) => m.message_for_user)))
      .catch(() => undefined); // the banner is a help, not essential
  }, []);
  return reasons;
}

function RetakeBanner({reasons}: {reasons: string[]}) {
  return (
    <div role="alert" className="mb-2 rounded-[16px] border border-red-200 bg-red-50 px-4 py-2.5 text-red-950 short-landscape:hidden">
      <p className="text-[14px] font-semibold">Let's fix these in the new photo:</p>
      <ul className="mt-1 space-y-0.5 text-[13.5px] leading-[1.4]">
        {reasons.map((r) => (
          <li key={r} className="flex gap-2">
            <span aria-hidden>✗</span>
            {r}
          </li>
        ))}
      </ul>
    </div>
  );
}
