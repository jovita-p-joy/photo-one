import {type Ref} from 'react';
import {cta, formatPrice, hero, pricing} from '../content';

const media = (f: string) => `${import.meta.env.BASE_URL}media/${f}`;

/**
 * The hero frame's type: a three-line headline and one readable line bottom
 * left, a compact print-sheet teaser bottom right. A soft light wash sits
 * under the type so it reads over the film.
 * Every `[data-out]` node is blurred away by the Stage as the camera moves.
 */
export function HeroCopy({ref}: {ref?: Ref<HTMLDivElement>}) {
  return (
    <div ref={ref} className="pointer-events-none absolute inset-0 z-10">
      <div
        data-out
        aria-hidden
        className="absolute inset-0 bg-[radial-gradient(60%_75%_at_0%_25%,rgb(243_241_236/0.92),transparent_72%),radial-gradient(45%_35%_at_0%_100%,rgb(243_241_236/0.85),transparent_75%)]"
      />

      <div className="absolute inset-x-0 top-0 mx-auto max-w-[1680px] px-5 pt-[clamp(124px,20vh,210px)] md:px-10">
        <h1 className="display text-ink max-md:text-[clamp(36px,9.6vw,56px)] md:text-[clamp(48px,4.4vw,92px)]">
          {hero.headline.map((line, li) => (
            <span key={li} data-out className="block">
              {line.map((part, pi) =>
                part.i ? (
                  <em key={pi} className="pr-[0.04em] text-paraiba-deep">
                    {part.t}
                  </em>
                ) : (
                  <span key={pi} className="uppercase">
                    {part.t}
                  </span>
                ),
              )}
            </span>
          ))}
        </h1>
        <a
          data-out
          href={cta.href}
          className="glint label pointer-events-auto mt-8 inline-flex h-12 items-center rounded-full bg-ink px-7 text-bone"
        >
          <span className="relative z-10">{cta.label} →</span>
        </a>
      </div>

      {/* Scroll hint */}
      <div data-out className="absolute inset-x-0 bottom-6 flex flex-col items-center gap-2 md:bottom-10">
        <span className="relative h-9 w-[22px] rounded-full border-2 border-ink/60 bg-bone/50" aria-hidden>
          <span className="scroll-dot absolute top-1.5 left-1/2 h-2 w-[3px] -translate-x-1/2 rounded-full bg-paraiba" />
        </span>
        <span className="rounded-full bg-bone/70 px-3 py-1 text-[13px] font-semibold text-ink/80">Scroll to see how it works</span>
      </div>

      <div className="relative mx-auto flex h-full max-w-[1680px] items-end justify-between gap-10 px-5 pb-8 md:px-10 md:pb-12">
        <p data-out className="max-w-[34ch] text-[14px] leading-[1.5] text-ink/75 max-md:hidden md:text-[15px]">
          {hero.line}
        </p>
        {/* Compact teaser: the print sheet */}
        <div data-out className="flex shrink-0 items-center gap-4 max-md:hidden">
          <div className="text-right">
            <p className="label text-ink/50">Includes</p>
            <p className="mt-1.5 text-[14px] font-medium text-ink">{pricing.note}</p>
            <p className="display mt-1 text-[22px] text-ink">{formatPrice(pricing.price)}</p>
          </div>
          <div className="size-[104px] overflow-hidden rounded-[22px] bg-stone shadow-[0_24px_60px_-18px_rgb(14_23_38/0.35)]">
            <img src={media('print-sheet.webp')} alt="" className="h-full w-full scale-[1.25] object-cover" />
          </div>
        </div>
      </div>
    </div>
  );
}
