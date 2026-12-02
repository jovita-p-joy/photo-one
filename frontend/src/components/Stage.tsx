import {useEffect, useRef} from 'react';
import {DURATION, FPS, FRAME_COUNT, FrameStore, type FrameSet} from '../lib/frames';
import {clamp, pinProgress, range} from '../lib/math';
import {onFrame} from '../lib/scroll';
import {CARDS, GUIDE_IN, GUIDE_OUT, HERO_OUT, OUTRO_IN, REMAP, STEP_SPANS, cardAmount, focalAt} from '../lib/timeline';
import {products} from '../content';
import {HeroCopy} from './HeroCopy';
import {Outro} from './Outro';
import {StepCard} from './StepCard';
import {StepGuide} from './StepGuide';

/** Frames fetched before the preloader lifts. */
const READY_AT = 24;
const CANVAS_BG = '#f3f1ec';

type Props = {onProgress: (loaded: number) => void};

/**
 * The pinned film. Scroll → film time (REMAP) → one decoded frame on a canvas.
 * While the film moves, a compact "How it works" box shows the current step;
 * when it pauses on a step, that box hides and a detailed card slides in from
 * the left. The film is always drawn in the space left free, below the top bar,
 * so the face is never covered or cut. All DOM writes happen in one rAF loop.
 */
export function Stage({onProgress}: Props) {
  const root = useRef<HTMLElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const heroRef = useRef<HTMLDivElement>(null);
  const outroRef = useRef<HTMLDivElement>(null);
  const guideRef = useRef<HTMLDivElement>(null);
  const cardRefs = useRef<(HTMLElement | null)[]>([]);

  useEffect(() => {
    const section = root.current!;
    const canvas = canvasRef.current!;
    const ctx = canvas.getContext('2d', {alpha: false})!;

    const mobile = () => window.innerWidth < 768;
    const set: FrameSet = mobile() ? 'm' : 'd';
    const holds = [0, 5, 10, 15, DURATION].map((s) => Math.round(s * FPS));
    const store = new FrameStore(set, holds, (n) => onProgress(Math.min(1, n / READY_AT)));
    store.onDecoded = () => {
      dirty = true;
    };

    // ---- sizes (measured on resize, never per frame) ---------------------
    let W = 0;
    let H = 0;
    let top = 80; // fixed top bar
    let guideW = 0;
    let guideL = 0;
    let guideH = 0;
    const cardSize: {w: number; h: number}[] = CARDS.map(() => ({w: 0, h: 0}));
    const resize = () => {
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      W = canvas.clientWidth;
      H = canvas.clientHeight;
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(H * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.imageSmoothingQuality = 'high';
      top = mobile() ? 64 : 80;
      const g = guideRef.current;
      guideW = g?.offsetWidth ?? 0;
      guideL = g?.offsetLeft ?? 0;
      guideH = g?.offsetHeight ?? 0;
      cardRefs.current.forEach((el, i) => {
        cardSize[i] = {w: el?.offsetWidth ?? 0, h: el?.offsetHeight ?? 0};
      });
      dirty = true;
    };
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);

    /** Cover-fit a frame into a rect, with the face (fx, fy) at the rect centre + offX. */
    const draw = (img: ImageBitmap, rx: number, ry: number, rw: number, rh: number, fx: number, fy: number, zoom: number, offX: number) => {
      const iw = img.width;
      const ih = img.height;
      const s = Math.max(rw / iw, rh / ih) * zoom;
      const vw = rw / s;
      const vh = rh / s;
      const sx = clamp(fx * iw - (rw / 2 + offX) / s, 0, iw - vw);
      const sy = clamp(fy * ih - vh / 2, 0, ih - vh);
      ctx.drawImage(img, sx, sy, vw, vh, rx, ry, rw, rh);
    };

    // ---- per-frame state ------------------------------------------------
    let playhead = 0;
    let last = performance.now();
    let dirty = true;
    let lastKey = '';
    let heroNodes: HTMLElement[] = [];
    let heroK = -1;
    let outroK = -1;
    let guideK = -1;
    let guideState = '';
    let ge = 0; // eased guide amount
    const cardE = CARDS.map(() => -1);

    const styleCard = (el: HTMLElement, e: number, isMobile: boolean) => {
      const off = (1 - e) * 104;
      el.style.transform = isMobile ? `translate3d(0, ${off}%, 0)` : `translate3d(${-off}%, 0, 0)`;
      el.style.visibility = e < 0.002 ? 'hidden' : 'visible';
      el.style.pointerEvents = e > 0.6 ? 'auto' : 'none';
      el.querySelectorAll<HTMLElement>('[data-k]').forEach((n, i) => {
        const t = clamp((e - 0.3 - i * 0.05) / 0.35);
        n.style.opacity = String(t);
        n.style.transform = `translate3d(0, ${((1 - t) * 18).toFixed(1)}px, 0)`;
      });
    };

    const tick = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const {p: u, rect} = pinProgress(section);
      if (rect.bottom < 0 || rect.top > window.innerHeight) return;
      const isMobile = mobile();

      // Playhead follows the scroll target closely.
      const target = REMAP.at(u);
      const diff = target - playhead;
      const step = Math.max(4, Math.abs(diff) * 10) * dt;
      playhead = Math.abs(diff) <= step ? target : playhead + Math.sign(diff) * step;
      const frameIndex = clamp(Math.round(playhead * FPS), 0, FRAME_COUNT - 1);
      store.focus(frameIndex);

      // Hero copy fades up and away (opacity + transform only).
      const hk = range(u, HERO_OUT[0], HERO_OUT[1]);
      if (hk !== heroK) {
        heroK = hk;
        if (!heroNodes.length) heroNodes = Array.from(heroRef.current?.querySelectorAll<HTMLElement>('[data-out]') ?? []);
        heroNodes.forEach((n, i) => {
          const k = clamp((hk - i * 0.08) / 0.6);
          n.style.opacity = String(1 - k);
          n.style.transform = `translate3d(0, ${(-k * 24).toFixed(1)}px, 0)`;
        });
        if (heroRef.current) heroRef.current.style.visibility = hk >= 1 ? 'hidden' : 'visible';
      }

      // Outro lines rise out of their masks.
      const ok = range(u, OUTRO_IN[0], OUTRO_IN[1]);
      if (ok !== outroK && outroRef.current) {
        outroK = ok;
        outroRef.current.style.visibility = ok <= 0 ? 'hidden' : 'visible';
        outroRef.current.querySelectorAll<HTMLElement>('[data-line]').forEach((n, i) => {
          const t = clamp((ok - i * 0.18) / 0.7);
          const e = 1 - Math.pow(1 - t, 3);
          n.style.transform = `translate3d(0, ${(1 - e) * 110}%, 0)`;
        });
        dirty = true;
      }

      // Detailed cards (from the left).
      let active = -1;
      let activeE = 0;
      CARDS.forEach((w, i) => {
        const e = cardAmount(u, w);
        if (e !== cardE[i]) {
          cardE[i] = e;
          const el = cardRefs.current[i];
          if (el) styleCard(el, e, isMobile);
          dirty = true;
        }
        if (e > activeE) {
          activeE = e;
          active = i;
        }
      });

      // Compact guide: visible through the film, hidden while a card is open.
      const base = Math.min(range(u, GUIDE_IN[0], GUIDE_IN[1]), 1 - range(u, GUIDE_OUT[0], GUIDE_OUT[1]));
      const g = base * (1 - clamp(activeE * 2.5));
      const guide = guideRef.current;
      if (guide) {
        if (g !== guideK) {
          guideK = g;
          const e = 1 - Math.pow(1 - g, 3);
          guide.style.visibility = g <= 0.001 ? 'hidden' : 'visible';
          guide.style.opacity = String(e);
          guide.style.translate = isMobile ? `0 ${((1 - e) * 30).toFixed(1)}px` : `${((e - 1) * 30).toFixed(1)}px 0`;
        }
        const idx = STEP_SPANS.findIndex(([a, b]) => playhead >= a && playhead < b + 0.001);
        const prog = idx >= 0 ? range(playhead, STEP_SPANS[idx][0], STEP_SPANS[idx][1]) : 0;
        const gs = `${idx}|${prog.toFixed(2)}`;
        if (gs !== guideState) {
          guideState = gs;
          guide.querySelectorAll<HTMLElement>('[data-step]').forEach((n, i) => {
            n.toggleAttribute('data-on', i === Math.max(0, idx));
            n.style.setProperty('--p', i < idx ? '1' : i === idx ? prog.toFixed(3) : '0');
          });
        }
      }
      ge += (g - ge) * Math.min(1, dt * 14);
      if (Math.abs(g - ge) < 0.002) ge = g;

      if (!W) return;
      const key = `${frameIndex}|${ok.toFixed(3)}|${ge.toFixed(3)}|${active}|${activeE.toFixed(3)}`;
      if (!dirty && key === lastKey) return;
      const img = store.nearest(frameIndex);
      if (!img) return;
      lastKey = key;
      dirty = false;

      // Free area for the film: below the top bar, beside / above whatever panel is open.
      let rx = 0;
      let rw = W;
      let rh = H - top;
      let offX = 0;
      const zoom = 1;
      if (isMobile) {
        const card = active >= 0 ? cardSize[active].h * activeE : 0;
        const box = (guideH + 12) * ge;
        rh = Math.max(H * 0.3, H - top - Math.max(card, box));
      } else if (active >= 0) {
        rx = cardSize[active].w * activeE;
        rw = W - rx;
      } else if (ge > 0) {
        // Film stays full width behind the box; on narrow screens the face
        // slides right just enough to clear it (never zooming, never leaving a gap).
        const faceHalf = 0.27 * rh;
        const need = guideL + guideW + 24 - (W / 2 - faceHalf);
        offX = Math.max(0, need) * ge;
      }

      const [fx0, fy] = focalAt(playhead);
      const fx = isMobile ? 0.5 : fx0;
      ctx.fillStyle = CANVAS_BG;
      ctx.fillRect(0, 0, W, H);
      draw(img, rx, top, rw, rh, fx, fy, zoom, offX);

      if (ok > 0) {
        ctx.fillStyle = `rgba(243,241,236,${(ok * 0.78).toFixed(3)})`;
        ctx.fillRect(0, 0, W, H);
      }
    };

    const off = onFrame(tick);
    const onResize = () => cardE.fill(-1);
    window.addEventListener('resize', onResize);
    return () => {
      off();
      store.destroy();
      ro.disconnect();
      window.removeEventListener('resize', onResize);
    };
  }, [onProgress]);

  return (
    <section ref={root} id="film" aria-label="How it works" className="relative h-[700svh] max-md:h-[640svh]">
      <div className="sticky top-0 h-svh overflow-hidden bg-canvas">
        <canvas ref={canvasRef} className="absolute inset-0 h-full w-full" aria-hidden />
        <HeroCopy ref={heroRef} />
        <StepGuide ref={guideRef} />
        {products.map((p, i) => (
          <StepCard
            key={p.id}
            index={i}
            ref={(el) => {
              cardRefs.current[i] = el;
            }}
            product={p}
          />
        ))}
        <Outro ref={outroRef} />
      </div>
    </section>
  );
}
