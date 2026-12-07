import {useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type Ref} from 'react';
import {createPortal} from 'react-dom';
import type {FileOut, Guide} from '../api/types';
import {outputName} from '../flow/links';

/**
 * Watermarked previews (Check page and order page): thumbnails that open a full-screen viewer
 * with zoom and pan, plus the optional head-size guides overlay.
 * Only the server's watermarked previews are shown here (CLAUDE.md rule 2).
 */
export function PreviewGallery({previews, guides, compact = false}: {previews: FileOut[]; guides: Record<string, Guide>; compact?: boolean}) {
  const [open, setOpen] = useState<number | null>(null);
  const [showGuides, setShowGuides] = useState(false);
  const thumbs = useRef<(HTMLButtonElement | null)[]>([]);
  const hasGuides = previews.some((p) => guideFor(guides, p));

  const lastOpen = useRef<number | null>(null);
  const close = useCallback(() => setOpen(null), []);
  // After the viewer has closed (and left the page), focus goes back to the thumbnail it was
  // opened from, so keyboard users continue where they were.
  useEffect(() => {
    if (open !== null) lastOpen.current = open;
    else if (lastOpen.current !== null) {
      thumbs.current[lastOpen.current]?.focus();
      lastOpen.current = null;
    }
  }, [open]);

  return (
    <>
      <ul className={`grid gap-3 ${previews.length > 1 ? 'grid-cols-2' : ''}`}>
        {previews.map((f, i) => (
          <li key={f.id} className="flex flex-col items-center">
            <button
              type="button"
              ref={(el) => {
                thumbs.current[i] = el;
              }}
              onClick={() => setOpen(i)}
              className="group relative block max-w-full cursor-zoom-in rounded-[10px] focus-visible:outline-3 focus-visible:outline-offset-2 focus-visible:outline-paraiba"
              aria-label={`Open ${outputName(f.output_id)} preview full screen`}
            >
              <GuidedImage
                file={f}
                guide={showGuides ? guideFor(guides, f) : undefined}
                labels={!compact && previews.length === 1}
                imgClass={`h-auto w-auto max-w-full rounded-[10px] bg-white object-contain shadow-sm ${compact ? 'max-h-[260px]' : 'max-h-[min(56svh,520px)]'}`}
              />
              {/* Zoom hint: always visible on touch screens (no hover there), on hover otherwise. */}
              <span className="pointer-events-none absolute right-2 bottom-2 grid size-8 place-items-center rounded-full bg-ink/70 text-bone opacity-90 transition-opacity md:opacity-0 md:group-hover:opacity-100 md:group-focus-visible:opacity-100" aria-hidden>
                <ZoomIcon />
              </span>
            </button>
            <span className="mt-1.5 text-[12.5px] text-ink/55">{outputName(f.output_id)}</span>
          </li>
        ))}
      </ul>
      {hasGuides && (
        <div className="mt-3 flex flex-col items-center gap-1.5">
          <GuidesToggle on={showGuides} onChange={setShowGuides} />
          {showGuides && <GuidesLegend />}
        </div>
      )}
      {open !== null && (
        <Lightbox previews={previews} guides={guides} index={open} onIndex={setOpen} showGuides={showGuides} onShowGuides={setShowGuides} hasGuides={hasGuides} onClose={close} />
      )}
    </>
  );
}

function guideFor(guides: Record<string, Guide>, f: FileOut): Guide | undefined {
  return f.output_id ? guides[f.output_id] : undefined;
}

/** The preview with the guides drawn on top. The wrapper takes the image's own size. */
function GuidedImage({file, guide, labels, imgClass, imgRef}: {file: FileOut; guide?: Guide; labels: boolean; imgClass: string; imgRef?: Ref<HTMLImageElement>}) {
  return (
    <span className="relative inline-block max-w-full align-top">
      <img
        ref={imgRef}
        src={file.url}
        alt={`Preview: ${outputName(file.output_id)} (watermarked)`}
        width={file.width_px ?? undefined}
        height={file.height_px ?? undefined}
        draggable={false}
        className={`block select-none ${imgClass}`}
      />
      {guide && <GuideOverlay guide={guide} labels={labels} />}
    </span>
  );
}

const pct = (v: number) => `${(v * 100).toFixed(2)}%`;

/**
 * The head-size check, drawn: the band where the top of the head may be (from the rule's
 * head-height range and where the chin is), the measured head top, and the chin line.
 * Positions are fractions of the photo's height, so the overlay fits it at any size or zoom.
 */
function GuideOverlay({guide, labels}: {guide: Guide; labels: boolean}) {
  const inBand = guide.top >= guide.top_min && guide.top <= guide.top_max;
  return (
    <span className="pointer-events-none absolute inset-0" data-testid="head-guides" aria-hidden>
      {/* allowed band for the head top */}
      <span className="absolute inset-x-0 border-y border-dashed border-paraiba-deep bg-paraiba/25" style={{top: pct(guide.top_min), height: pct(guide.top_max - guide.top_min)}} />
      {/* measured head top */}
      <span className={`absolute inset-x-0 h-0 border-t-2 ${inBand ? 'border-paraiba-deep' : 'border-amber-500'}`} style={{top: pct(guide.top)}} />
      {/* chin */}
      <span className="absolute inset-x-0 h-0 border-t-2 border-red-600" style={{top: pct(guide.chin)}} />
      {labels && (
        <>
          <GuideLabel top={guide.top_max} className="bg-paraiba-deep">Head top allowed ↑</GuideLabel>
          <GuideLabel top={guide.chin} className="bg-red-600">Chin</GuideLabel>
        </>
      )}
    </span>
  );
}

function GuideLabel({top, className, children}: {top: number; className: string; children: string}) {
  return (
    <span className={`absolute right-1 mt-1 rounded px-1.5 py-0.5 text-[10.5px] leading-none font-semibold whitespace-nowrap text-white ${className}`} style={{top: pct(top)}}>
      {children}
    </span>
  );
}

function GuidesToggle({on, onChange, dark = false}: {on: boolean; onChange: (v: boolean) => void; dark?: boolean}) {
  return (
    <label className={`inline-flex min-h-10 cursor-pointer items-center gap-2.5 text-[13.5px] font-medium select-none ${dark ? 'text-bone' : 'text-ink/75'}`}>
      <input type="checkbox" role="switch" checked={on} onChange={(e) => onChange(e.target.checked)} className="peer sr-only" />
      <span
        className={`relative h-6 w-10 shrink-0 rounded-full transition-colors peer-focus-visible:outline-3 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-paraiba ${on ? 'bg-paraiba' : dark ? 'bg-white/25' : 'bg-ink/20'}`}
        aria-hidden
      >
        <span className={`absolute top-0.5 left-0.5 size-5 rounded-full bg-white shadow transition-transform ${on ? 'translate-x-4' : ''}`} />
      </span>
      Show head-size guides
    </label>
  );
}

function GuidesLegend({dark = false}: {dark?: boolean}) {
  return (
    <p className={`flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-center text-[12px] ${dark ? 'text-bone/80' : 'text-ink/60'}`}>
      <span className="inline-flex items-center gap-1.5">
        <span className="inline-block h-3 w-5 border-y border-dashed border-paraiba-deep bg-paraiba/30" aria-hidden />
        Top of the head must be in this band
      </span>
      <span className="inline-flex items-center gap-1.5">
        <span className="inline-block h-0 w-5 border-t-2 border-red-600" aria-hidden />
        Chin
      </span>
    </p>
  );
}

// ---------------------------------------------------------------- full-screen viewer

const MIN_SCALE = 1;
const MAX_SCALE = 5;
const DOUBLE_TAP_SCALE = 2.5;

type View = {s: number; x: number; y: number}; // scale, then pan (px, from the centred position)
const FIT: View = {s: 1, x: 0, y: 0};

function Lightbox({
  previews,
  guides,
  index,
  onIndex,
  showGuides,
  onShowGuides,
  hasGuides,
  onClose,
}: {
  previews: FileOut[];
  guides: Record<string, Guide>;
  index: number;
  onIndex: (i: number) => void;
  showGuides: boolean;
  onShowGuides: (v: boolean) => void;
  hasGuides: boolean;
  onClose: () => void;
}) {
  const file = previews[index];
  const many = previews.length > 1;
  const [view, setView] = useState<View>(FIT);
  const viewRef = useRef(view); // the latest view, for pointer/wheel handlers between renders
  viewRef.current = view;
  const dialog = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const img = useRef<HTMLImageElement>(null);

  const go = useCallback((d: number) => onIndex((index + d + previews.length) % previews.length), [index, onIndex, previews.length]);
  useEffect(() => setView(FIT), [index]); // a new photo starts fitted to the screen

  /** Keep the photo on screen: at scale s it can move at most by its overflow on each side. */
  const clamp = useCallback((v: View): View => {
    const s = Math.min(MAX_SCALE, Math.max(MIN_SCALE, v.s));
    const st = stage.current, im = img.current;
    if (!st || !im) return {s, x: 0, y: 0};
    // offsetWidth/Height: the fitted size, unaffected by the CSS transform.
    const maxX = Math.max(0, (im.offsetWidth * s - st.clientWidth) / 2);
    const maxY = Math.max(0, (im.offsetHeight * s - st.clientHeight) / 2);
    return {s, x: Math.min(maxX, Math.max(-maxX, v.x)), y: Math.min(maxY, Math.max(-maxY, v.y))};
  }, []);

  /**
   * Zoom to scale s2 keeping the screen point (cx, cy) still (under the cursor / between the
   * fingers). With p = point relative to the stage centre, the photo point under it is
   * (p - pan) / s; it stays under p if the new pan is p - s2 * (p - pan) / s.
   */
  const zoomAt = useCallback(
    (s2: number, cx: number, cy: number) => {
      const st = stage.current;
      if (!st) return;
      const r = st.getBoundingClientRect();
      const px = cx - (r.left + r.width / 2), py = cy - (r.top + r.height / 2);
      const v = viewRef.current;
      const s = Math.min(MAX_SCALE, Math.max(MIN_SCALE, s2));
      setView(clamp({s, x: px - (s / v.s) * (px - v.x), y: py - (s / v.s) * (py - v.y)}));
    },
    [clamp],
  );
  const zoomBy = (f: number) => {
    const r = stage.current?.getBoundingClientRect();
    if (r) zoomAt(viewRef.current.s * f, r.left + r.width / 2, r.top + r.height / 2);
  };

  // Keyboard, body scroll lock, focus.
  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialog.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
      else if (e.key === 'ArrowRight' && many) go(1);
      else if (e.key === 'ArrowLeft' && many) go(-1);
      else if (e.key === '+' || e.key === '=') zoomBy(1.5);
      else if (e.key === '-') zoomBy(1 / 1.5);
      else if (e.key === 'Tab') trapFocus(e, dialog.current);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      document.body.style.overflow = prev;
    };
    // zoomBy is left out of the dependencies on purpose: it only reads refs.
  }, [onClose, go, many]);

  // Wheel zoom. Added by hand: React's onWheel is passive, so it could not stop the page scroll.
  useEffect(() => {
    const st = stage.current;
    if (!st) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      // Trackpad pinch arrives as wheel + ctrlKey with small deltas; one formula fits both.
      zoomAt(viewRef.current.s * Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)), e.clientX, e.clientY);
    };
    st.addEventListener('wheel', onWheel, {passive: false});
    return () => st.removeEventListener('wheel', onWheel);
  }, [zoomAt]);

  // Re-clamp when the window changes size (phone rotated).
  useLayoutEffect(() => {
    const onResize = () => setView((v) => clamp(v));
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [clamp]);

  // Pointer Events cover mouse, pen and touch: 1 pointer pans, 2 pointers pinch.
  const pointers = useRef(new Map<number, {x: number; y: number}>());
  const moved = useRef(false); // a drag/pinch happened: the pointerup is not a tap
  const lastTap = useRef({t: 0, x: 0, y: 0});

  const onPointerDown = (e: ReactPointerEvent) => {
    if ((e.target as HTMLElement).closest('button,label')) return;
    stage.current?.setPointerCapture(e.pointerId);
    pointers.current.set(e.pointerId, {x: e.clientX, y: e.clientY});
    if (pointers.current.size === 1) moved.current = false;
  };
  const onPointerMove = (e: ReactPointerEvent) => {
    const pts = pointers.current;
    const old = pts.get(e.pointerId);
    if (!old) return;
    if (pts.size === 1) {
      const dx = e.clientX - old.x, dy = e.clientY - old.y;
      if (Math.abs(dx) + Math.abs(dy) > 2) moved.current = true;
      const v = viewRef.current;
      if (v.s > 1) setView(clamp({s: v.s, x: v.x + dx, y: v.y + dy}));
      pts.set(e.pointerId, {x: e.clientX, y: e.clientY});
    } else if (pts.size === 2) {
      // Pinch: scale by the change in finger distance, around the midpoint between them.
      const other = [...pts.entries()].find(([id]) => id !== e.pointerId)![1];
      const before = Math.hypot(old.x - other.x, old.y - other.y);
      const after = Math.hypot(e.clientX - other.x, e.clientY - other.y);
      moved.current = true;
      pts.set(e.pointerId, {x: e.clientX, y: e.clientY});
      if (before > 0) zoomAt(viewRef.current.s * (after / before), (e.clientX + other.x) / 2, (e.clientY + other.y) / 2);
    }
  };
  const onPointerUp = (e: ReactPointerEvent) => {
    const pts = pointers.current;
    if (!pts.delete(e.pointerId) || pts.size > 0 || moved.current) return;
    // A tap. Double tap (touch) / double click (mouse) toggles zoom; a single tap on the
    // dark area around the photo closes the viewer.
    const now = performance.now();
    const t = lastTap.current;
    if (now - t.t < 300 && Math.hypot(e.clientX - t.x, e.clientY - t.y) < 30) {
      lastTap.current = {t: 0, x: 0, y: 0};
      zoomAt(viewRef.current.s > 1 ? 1 : DOUBLE_TAP_SCALE, e.clientX, e.clientY);
      return;
    }
    lastTap.current = {t: now, x: e.clientX, y: e.clientY};
    const onPhoto = img.current?.contains(e.target as Node) || (e.target as HTMLElement).closest('[data-photo]');
    if (!onPhoto && viewRef.current.s === 1) {
      // Wait out the double-tap window, so a double tap near the photo does not close it.
      const at = now;
      setTimeout(() => {
        if (lastTap.current.t === at) onClose();
      }, 300);
    }
  };
  const onPointerCancel = (e: ReactPointerEvent) => {
    pointers.current.delete(e.pointerId);
  };

  const guide = showGuides ? guideFor(guides, file) : undefined;
  const zoomed = view.s > 1.001;

  return createPortal(
    <div ref={dialog} role="dialog" aria-modal="true" aria-label={`${outputName(file.output_id)} preview`} tabIndex={-1} className="fixed inset-0 z-50 flex flex-col bg-ink text-bone outline-none">
      {/* top bar */}
      <div className="flex items-center gap-3 px-3 pt-[max(env(safe-area-inset-top),8px)] pb-2 sm:px-5">
        <p className="min-w-0 flex-1 truncate text-[15px] font-semibold" aria-live="polite">
          {outputName(file.output_id)}
          {many && (
            <span className="ml-2 font-normal text-bone/60">
              {index + 1} / {previews.length}
            </span>
          )}
        </p>
        {hasGuides && (
          <span className="max-sm:hidden">
            <GuidesToggle on={showGuides} onChange={onShowGuides} dark />
          </span>
        )}
        <button type="button" onClick={onClose} className="grid size-11 shrink-0 place-items-center rounded-full bg-white/10 hover:bg-white/20 focus-visible:outline-3 focus-visible:outline-paraiba" aria-label="Close preview">
          <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden>
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </div>

      {/* the photo */}
      <div
        ref={stage}
        className={`relative flex min-h-0 flex-1 touch-none items-center justify-center overflow-hidden select-none ${zoomed ? 'cursor-grab active:cursor-grabbing' : 'cursor-zoom-in'}`}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerCancel}
      >
        <div data-photo style={{transform: `translate(${view.x}px, ${view.y}px) scale(${view.s})`}} className="will-change-transform">
          <GuidedImage key={file.id} file={file} guide={guide} labels imgRef={img} imgClass="max-h-[calc(100svh-150px)] max-w-[calc(100vw-24px)] h-auto w-auto bg-white object-contain" />
        </div>
        {many && (
          <>
            <NavButton side="left" onClick={() => go(-1)} label={`Show ${outputName(previews[(index - 1 + previews.length) % previews.length].output_id)}`} />
            <NavButton side="right" onClick={() => go(1)} label={`Show ${outputName(previews[(index + 1) % previews.length].output_id)}`} />
          </>
        )}
      </div>

      {/* bottom bar */}
      <div className="flex flex-col items-center gap-1.5 px-3 pt-2 pb-[max(env(safe-area-inset-bottom),10px)]">
        {hasGuides && (
          <span className="sm:hidden">
            <GuidesToggle on={showGuides} onChange={onShowGuides} dark />
          </span>
        )}
        {guide && <GuidesLegend dark />}
        <div className="flex items-center gap-2">
          <ZoomButton onClick={() => zoomBy(1 / 1.5)} disabled={!zoomed} label="Zoom out">−</ZoomButton>
          <button type="button" onClick={() => setView(FIT)} className="min-h-11 min-w-16 rounded-full px-3 text-[13px] tabular-nums text-bone/80 hover:bg-white/10" aria-label="Reset zoom">
            {Math.round(view.s * 100)}%
          </button>
          <ZoomButton onClick={() => zoomBy(1.5)} disabled={view.s >= MAX_SCALE} label="Zoom in">+</ZoomButton>
        </div>
        <p className="text-[11.5px] text-bone/50">
          <span className="max-md:hidden">Scroll to zoom · drag to move · Esc to close</span>
          <span className="md:hidden">Pinch to zoom · drag to move</span>
        </p>
      </div>
    </div>,
    document.body,
  );
}

function NavButton({side, onClick, label}: {side: 'left' | 'right'; onClick: () => void; label: string}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      className={`absolute top-1/2 grid size-11 -translate-y-1/2 place-items-center rounded-full bg-ink/60 text-bone shadow-lg ring-1 ring-white/15 hover:bg-ink/80 focus-visible:outline-3 focus-visible:outline-paraiba ${side === 'left' ? 'left-2 sm:left-4' : 'right-2 sm:right-4'}`}
    >
      <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d={side === 'left' ? 'M15 5l-7 7 7 7' : 'M9 5l7 7-7 7'} />
      </svg>
    </button>
  );
}

function ZoomButton({onClick, disabled, label, children}: {onClick: () => void; disabled: boolean; label: string; children: string}) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} aria-label={label} className="grid size-11 place-items-center rounded-full bg-white/10 text-[20px] leading-none hover:bg-white/20 disabled:opacity-35">
      {children}
    </button>
  );
}

function ZoomIcon() {
  return (
    <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden>
      <circle cx="11" cy="11" r="6.5" />
      <path d="M20 20l-4.2-4.2M11 8v6M8 11h6" />
    </svg>
  );
}

/** Keep Tab inside the dialog (it is modal). */
function trapFocus(e: KeyboardEvent, root: HTMLElement | null) {
  if (!root) return;
  const items = [...root.querySelectorAll<HTMLElement>('button:not([disabled]), input')];
  if (items.length === 0) return;
  const first = items[0], last = items[items.length - 1];
  const active = document.activeElement;
  if (e.shiftKey && (active === first || active === root)) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && active === last) {
    e.preventDefault();
    first.focus();
  }
}
