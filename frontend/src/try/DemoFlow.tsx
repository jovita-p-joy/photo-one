/**
 * The camera page of the demo build (no server): the start page's choice -> tips + camera or
 * upload (the real CameraPage, in its demo mode) -> result with checks and downloads, all on
 * one page in React state. Rules are bundled, the face model and the segmenter run in the
 * browser (src/try), and the photo never leaves the device.
 */
import {useEffect, useMemo, useRef, useState, type ReactNode} from 'react';
import {CameraPage} from '../camera/CameraPage';
import type {Photo} from '../camera/capture';
import {FaceTracker} from '../camera/faceTracker';
import {DemoBanner} from '../demo/DemoBanner';
import {FlowHeader, FlowStepLine} from '../flow/FlowHeader';
import {readSelection, selectionQuery} from '../flow/selection';
import {blocking, CHECK_LABEL} from './checks';
import {loadSegmenter, type LoadProgress, type Segmenter} from './models';
import {PhotoError, processPhoto, type DemoResult} from './process';
import {DEMO_COUNTRIES, demoGuide, type DemoDoc} from './rules';

type Step = {name: 'camera'} | {name: 'processing'; photo: Photo} | {name: 'result'; photo: Photo; result: DemoResult} | {name: 'error'; photo: Photo; message: string};

const selection = readSelection();
// Back to the start page with the same choice selected.
const startHref = selection ? `/start.html?${selectionQuery(selection)}` : '/start.html';

export function DemoFlow() {
  const doc = useMemo(() => DEMO_COUNTRIES.flatMap((c) => c.docs).find((d) => d.slug === selection?.doc) ?? null, []);
  const [step, setStep] = useState<Step>({name: 'camera'});
  const [cameraKey, setCameraKey] = useState(0);
  const tracker = useFaceTracker();
  // The cut-out model loads in the background from the start (the tips screen shows first).
  const seg = useSegmenter(Boolean(doc));
  const rules = useMemo(() => (doc && selection ? demoGuide(doc, selection.subject) : null), [doc]);

  // No (known) document chosen: the start page first.
  useEffect(() => {
    if (!doc) location.replace('/start.html');
  }, [doc]);

  // The photo's object URL is freed when the step no longer shows it.
  const shownUrl = 'photo' in step ? step.photo.url : null;
  useEffect(
    () => () => {
      if (shownUrl) URL.revokeObjectURL(shownUrl);
    },
    [shownUrl],
  );

  // Each new step starts at the top of the page (phones scroll the result).
  // Braces: newer browsers return a Promise from scrollTo, which React would take as a cleanup.
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [step.name]);

  async function use(taken: Photo) {
    if (!rules || !tracker.value) return;
    // Own object URL: the camera page frees its URL when it closes (the result still shows it).
    const photo = {...taken, url: URL.createObjectURL(taken.blob)};
    setStep({name: 'processing', photo});
    try {
      const s = await seg.promise;
      const result = await processPhoto(photo.blob, tracker.value, s, rules);
      console.info('[try] timings (ms)', result.timings, 'model', s.kind, s.backend);
      setStep({name: 'result', photo, result});
    } catch (e) {
      const message = e instanceof PhotoError ? e.message : 'Something went wrong while making your photo. Please try again.';
      if (!(e instanceof PhotoError)) console.error(e);
      setStep({name: 'error', photo, message});
    }
  }
  function again() {
    setCameraKey((k) => k + 1); // fresh camera page: back to its tips screen
    setStep({name: 'camera'});
  }

  if (step.name === 'camera' && doc && rules) {
    return (
      <CameraPage
        key={cameraKey}
        demo={{
          rules,
          tracker: tracker.value,
          trackerFailed: tracker.failed,
          onUse: (p) => void use(p),
          onBack: () => (location.href = startHref),
          header: (
            <>
              <DemoBanner />
              <FlowHeader current={1} backHref={startHref} backLabel="← Back" />
            </>
          ),
          tipsExtra: <ModelStatus seg={seg} />,
        }}
      />
    );
  }

  // Processing / result: the flow's "Check" step (the downloads are on it: no payment here).
  return (
    <div className="min-h-svh bg-canvas text-ink">
      <DemoBanner />
      <FlowHeader current={2} backHref={startHref} backLabel="← Change document" />
      <main className="mx-auto w-full max-w-[1100px] px-4 pt-5 pb-12 md:px-8 md:pt-8">
        <FlowStepLine current={2} className="mb-3" />
        {step.name === 'processing' && <Processing photo={step.photo} seg={seg} />}
        {step.name === 'error' && (
          <Panel className="mx-auto max-w-[520px] p-6 text-center">
            <h1 className="display text-[32px] leading-tight">We couldn't make this photo</h1>
            <p className="mt-2 text-[15px] text-ink/70">{step.message}</p>
            <button type="button" onClick={again} className="mt-5 h-12 rounded-full bg-ink px-6 text-[15px] font-semibold text-bone">
              Take another photo
            </button>
          </Panel>
        )}
        {step.name === 'result' && doc && <Result doc={doc} photo={step.photo} result={step.result} onAgain={again} onChange={() => (location.href = startHref)} />}
      </main>
    </div>
  );
}

// ------------------------------------------------------------------ models

/** The face model starts loading as soon as the page opens (the camera guide needs it first). */
function useFaceTracker() {
  const [state, setState] = useState<{value: FaceTracker | null; failed: boolean}>({value: null, failed: false});
  useEffect(() => {
    let alive = true;
    let made: FaceTracker | null = null;
    FaceTracker.create()
      .then((t) => {
        if (!alive) return t.close();
        made = t;
        t.prepareStill(); // the still-photo model loads while the person reads the tips
        setState({value: t, failed: false});
      })
      .catch(() => alive && setState({value: null, failed: true}));
    return () => {
      alive = false;
      made?.close();
    };
  }, []);
  return state;
}

type SegState = {promise: Promise<Segmenter>; progress: LoadProgress | null; ready: Segmenter | null};

/** The segmenter loads once `start` turns true (the tips screen), in the background. */
function useSegmenter(start: boolean): SegState {
  const [progress, setProgress] = useState<LoadProgress | null>(null);
  const [ready, setReady] = useState<Segmenter | null>(null);
  const resolve = useRef<(s: Segmenter) => void>(null);
  const reject = useRef<(e: unknown) => void>(null);
  const [promise] = useState(() => {
    const p = new Promise<Segmenter>((ok, fail) => {
      resolve.current = ok;
      reject.current = fail;
    });
    p.catch(() => undefined); // a failure is reported where it is awaited (use())
    return p;
  });
  const started = useRef(false);
  useEffect(() => {
    if (!start || started.current) return;
    started.current = true;
    loadSegmenter(setProgress).then(
      (s) => {
        setReady(s);
        resolve.current?.(s);
      },
      (e) => reject.current?.(e),
    );
  }, [start]);
  return {promise, progress, ready};
}

/** Small line on the tips card: the cut-out model's download, then "ready". */
function ModelStatus({seg}: {seg: SegState}) {
  if (seg.ready) {
    return (
      <p className="mt-1.5 text-center text-[11.5px] text-paraiba-deep">
        ✓ Studio cut-out ready{seg.ready.kind === 'light' ? ' (light model on this device)' : ''}
      </p>
    );
  }
  const p = seg.progress;
  const pct = p?.total ? Math.round((p.loaded / p.total) * 100) : null;
  return (
    <div className="mt-2" role="status">
      <p className="text-center text-[11.5px] text-ink/50">Preparing the studio cut-out on your device{pct != null ? ` · ${pct}%` : '…'}</p>
      <div className="mx-auto mt-1 h-1 w-40 overflow-hidden rounded-full bg-ink/10" aria-hidden>
        <div className="h-full rounded-full bg-paraiba transition-[width] duration-200" style={{width: `${pct ?? 5}%`}} />
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ pieces

function Panel({children, className = ''}: {children: ReactNode; className?: string}) {
  return <div className={`rounded-[22px] border border-white/70 bg-bone/70 shadow-[0_10px_40px_-20px_rgb(14_23_38/0.35)] backdrop-blur-xl ${className}`}>{children}</div>;
}

function Processing({photo, seg}: {photo: Photo; seg: SegState}) {
  const p = seg.progress;
  const waiting = !seg.ready;
  const pct = p?.total ? Math.round((p.loaded / p.total) * 100) : null;
  return (
    <div className="mx-auto flex max-w-[520px] flex-col items-center gap-4 text-center">
      <img src={photo.url} alt="" className="max-h-[50svh] rounded-[18px] opacity-60" />
      <p className="flex items-center gap-3 text-[17px] font-semibold" role="status">
        <span className="size-5 shrink-0 animate-spin rounded-full border-[3px] border-paraiba border-t-transparent motion-reduce:animate-none" aria-hidden />
        {waiting ? `Preparing the studio cut-out${pct != null ? ` · ${pct}%` : '…'}` : 'Making your studio photo…'}
      </p>
      <p className="text-[13px] text-ink/55">All on this device — nothing is uploaded.</p>
    </div>
  );
}

function Result({doc, photo, result, onAgain, onChange}: {doc: DemoDoc; photo: Photo; result: DemoResult; onAgain: () => void; onChange: () => void}) {
  const urls = useMemo(() => (result.out ? {digital: URL.createObjectURL(result.out.digital), sheet: URL.createObjectURL(result.out.sheet)} : null), [result]);
  useEffect(
    () => () => {
      if (urls) Object.values(urls).forEach(URL.revokeObjectURL);
    },
    [urls],
  );
  const stops = blocking(result.checks);
  const name = doc.slug.replace(/[^a-z0-9-]/gi, '');

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
      <section aria-label="Your photo" className="flex flex-col items-center gap-3">
        {urls ? (
          <>
            <img src={urls.digital} alt="Your studio photo on white" className="w-full max-w-[480px] rounded-[10px] shadow-[0_20px_60px_-30px_rgb(14_23_38/0.6)]" />
            <details className="w-full max-w-[480px] text-[13px] text-ink/60">
              <summary className="cursor-pointer">Before (your original photo)</summary>
              <img src={photo.url} alt="Your original photo" className="mt-2 w-full rounded-[10px]" />
            </details>
          </>
        ) : (
          <img src={photo.url} alt="The photo you took" className="w-full max-w-[480px] rounded-[10px] opacity-80" />
        )}
      </section>

      <aside className="flex flex-col gap-3">
        <Panel className="p-5">
          <p className="text-[11.5px] font-semibold tracking-[0.08em] text-paraiba-deep uppercase">{doc.name} · demo</p>
          <h1 className="display mt-1 text-[30px] leading-tight">{stops.length ? 'Let’s take it again' : 'Your studio photo'}</h1>
          <ul className="mt-3 space-y-1.5">
            {result.checks.map((c) => (
              <li key={c.id} className="flex gap-2 text-[13.5px] leading-[1.4]">
                <span className={c.passed ? 'text-paraiba-deep' : c.level === 'warn' ? 'text-amber-600' : 'text-red-600'} aria-hidden>
                  {c.passed ? '✓' : c.level === 'warn' ? '!' : '✗'}
                </span>
                <span>
                  <span className="font-medium">{CHECK_LABEL[c.id] ?? c.id}</span>
                  {!c.passed && <span className="block text-ink/65">{c.message_for_user}</span>}
                </span>
              </li>
            ))}
          </ul>
          {result.out?.hint && <p className="mt-3 rounded-[12px] bg-amber-50 px-3 py-2 text-[13px] leading-[1.4] text-amber-950">{result.out.hint}</p>}
        </Panel>

        {urls && (
          <Panel className="flex flex-col gap-2 p-5">
            <a href={urls.digital} download={`photo-one-${name}-studio.jpg`} className="flex h-12 items-center justify-center rounded-full bg-ink text-[15px] font-semibold text-bone">
              Download photo (JPEG, 1350 × 1800)
            </a>
            <a href={urls.sheet} download={`photo-one-${name}-print-4x6.jpg`} className="flex h-12 items-center justify-center rounded-full border border-ink/20 bg-white/70 text-[15px] font-semibold">
              Download 4×6 print sheet
            </a>
            <p className="text-[11.5px] leading-snug text-ink/50">Demo studio portrait — not for official applications. The print sheet has cut marks; print at 100 % (no scaling) on 4×6 in photo paper.</p>
          </Panel>
        )}

        <div className="flex gap-2">
          <button type="button" onClick={onAgain} className="h-12 flex-1 rounded-full bg-paraiba text-[15px] font-semibold text-ink">
            {stops.length ? 'Retake' : 'Take another'}
          </button>
          <button type="button" onClick={onChange} className="h-12 flex-1 rounded-full border border-ink/15 bg-bone/80 text-[15px] font-semibold">
            Change document
          </button>
        </div>
      </aside>
    </div>
  );
}
