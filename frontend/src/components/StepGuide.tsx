import {type Ref} from 'react';
import {products} from '../content';

/**
 * Compact "How it works" box: white frosted glass floating over the film.
 * Shown while the film moves between steps; hidden whenever a detailed
 * StepCard is open. The Stage drives it directly:
 *  - `opacity` / `translate` for showing and hiding,
 *  - `data-on` on the active step, `--p` (0–1) on its progress bar.
 */
export function StepGuide({ref}: {ref?: Ref<HTMLDivElement>}) {
  return (
    <div
      ref={ref}
      style={{visibility: 'hidden'}}
      className="absolute z-20 will-change-transform
        max-md:inset-x-3 max-md:bottom-3
        md:top-[calc(50%+40px)] md:left-[clamp(16px,2.4vw,40px)] md:w-[clamp(250px,19vw,300px)] md:-translate-y-1/2"
    >
      <div className="rounded-[18px] bg-white/65 p-4 text-ink shadow-[0_18px_50px_-24px_rgb(14_23_38/0.3)] ring-1 ring-white/60 backdrop-blur-md">
        <p className="px-1 text-[11px] font-semibold tracking-[0.08em] text-paraiba-deep uppercase">How it works</p>
        <ol className="mt-2 space-y-0.5">
          {products.map((p, i) => (
            <li
              key={p.id}
              data-step
              className="group rounded-[12px] px-2 py-2 transition-colors duration-300 data-[on]:bg-white/70 max-md:hidden max-md:data-[on]:block"
            >
              <div className="flex items-center gap-2.5">
                <span className="grid size-6 shrink-0 place-items-center rounded-full bg-ink/8 text-[12px] font-semibold text-ink/50 transition-colors duration-300 group-data-[on]:bg-paraiba group-data-[on]:text-white">
                  {i + 1}
                </span>
                <p className="text-[14px] leading-tight font-semibold text-ink/50 transition-colors duration-300 group-data-[on]:text-ink">
                  {p.guide.title}
                </p>
              </div>
              <div className="grid grid-rows-[0fr] transition-[grid-template-rows] duration-300 group-data-[on]:grid-rows-[1fr]">
                <div className="overflow-hidden">
                  <p className="pt-1.5 pl-[34px] text-[12.5px] leading-[1.45] text-ink/70">{p.guide.line}</p>
                  <div className="mt-2 ml-[34px] h-[3px] overflow-hidden rounded-full bg-ink/10">
                    <div className="h-full origin-left rounded-full bg-paraiba" style={{transform: 'scaleX(var(--p, 0))'}} />
                  </div>
                </div>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}