import {useEffect, useRef} from 'react';
import {CARDS} from '../lib/timeline';
import {onFrame, scrollToY} from '../lib/scroll';

const STOPS = ['Start', 'Line up your face', 'Background fixed', 'Official size', 'Done'];

/**
 * Step rail on the right edge: a thin line that fills green as you scroll,
 * with a dot for each stop (start, the three step pauses, the summary
 * section). The current stop shows its name; every dot is clickable.
 * Hidden over the dark footer. All updates are direct DOM writes.
 */
export function ScrollRail() {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = ref.current!;
    const dots = Array.from(el.querySelectorAll<HTMLButtonElement>('[data-stop]'));
    const fill = el.querySelector<HTMLElement>('[data-fill]')!;
    let anchors: number[] = [];
    let state = '';

    /** Page Y of each stop: film start, middle of each card pause, the summary section. */
    const measure = () => {
      const film = document.getElementById('film');
      const steps = document.getElementById('steps');
      if (!film || !steps) return;
      const top = film.getBoundingClientRect().top + window.scrollY;
      const span = film.offsetHeight - window.innerHeight;
      anchors = [
        0,
        ...CARDS.map((c) => top + span * ((c.inB + c.outA) / 2)),
        steps.getBoundingClientRect().top + window.scrollY - 80,
      ];
    };

    dots.forEach((d, i) =>
      d.addEventListener('click', () => {
        measure();
        scrollToY(anchors[i], false);
      }),
    );

    const off = onFrame(() => {
      if (!anchors.length) measure();
      const y = window.scrollY;
      // Piecewise progress between stops, so each dot sits at an equal spacing.
      let k = 0;
      for (let i = 0; i < anchors.length - 1; i++) {
        const a = anchors[i];
        const b = anchors[i + 1];
        if (y >= b) k = i + 1;
        else if (y > a) k = i + (y - a) / (b - a);
      }
      const active = Math.min(anchors.length - 1, Math.round(k));
      const footer = document.querySelector('footer');
      const hide = footer ? footer.getBoundingClientRect().top < window.innerHeight * 0.55 : false;
      const s = `${k.toFixed(3)}|${active}|${hide}`;
      if (s === state) return;
      state = s;
      fill.style.transform = `scaleY(${(k / (anchors.length - 1)).toFixed(4)})`;
      dots.forEach((d, i) => {
        d.toggleAttribute('data-on', i === active);
        d.toggleAttribute('data-done', i <= k + 0.001);
      });
      el.style.opacity = hide ? '0' : '1';
      el.style.pointerEvents = hide ? 'none' : 'auto';
    });

    window.addEventListener('resize', measure);
    // Fonts and images change heights after load: re-measure once things settle.
    const t = window.setTimeout(measure, 1500);
    return () => {
      off();
      window.removeEventListener('resize', measure);
      window.clearTimeout(t);
    };
  }, []);

  return (
    <nav
      ref={ref}
      aria-label="Page progress"
      className="fixed top-1/2 right-[clamp(10px,1.4vw,24px)] z-30 -translate-y-1/2 transition-opacity duration-500 max-md:right-2"
    >
      <div className="relative flex h-[clamp(220px,40vh,340px)] flex-col items-end justify-between">
        {/* track + green fill, centred under the dots */}
        <span aria-hidden className="absolute top-1.5 right-[5px] bottom-1.5 w-[2px] rounded-full bg-ink/12 max-md:right-[3px]" />
        <span
          aria-hidden
          data-fill
          className="absolute top-1.5 right-[5px] bottom-1.5 w-[2px] origin-top rounded-full bg-paraiba max-md:right-[3px]"
          style={{transform: 'scaleY(0)'}}
        />
        {STOPS.map((label, i) => (
          <button
            key={label}
            type="button"
            data-stop
            aria-label={`Go to: ${label}`}
            className="group relative flex items-center gap-2"
          >
            <span className="pointer-events-none rounded-full bg-ink px-2.5 py-1 text-[12px] font-medium whitespace-nowrap text-bone opacity-0 transition-opacity duration-300 group-hover:opacity-100 group-data-[on]:opacity-100 max-md:hidden">
              {i > 0 && i < STOPS.length - 1 ? `${i} · ` : ''}
              {label}
            </span>
            <span className="relative z-10 size-3 rounded-full border-2 border-ink/25 bg-canvas transition-all duration-300 group-data-[done]:border-paraiba group-data-[on]:scale-125 group-data-[on]:border-paraiba group-data-[on]:bg-paraiba max-md:size-2" />
          </button>
        ))}
      </div>
    </nav>
  );
}
