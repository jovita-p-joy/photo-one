import type {CSSProperties} from 'react';
import {closing, countries, cta, formatPrice, pricing, products} from '../content';
import {useReveals} from '../hooks/useReveals';

const media = (f: string) => `${import.meta.env.BASE_URL}media/${f}`;

/**
 * After the film unpins: a light sheet with rounded shoulders rises over the
 * last frame, holding the three steps, the supported countries and pricing.
 */
export function Closing() {
  const ref = useReveals<HTMLElement>();

  return (
    <section
      ref={ref}
      id="steps"
      className="relative z-10 -mt-[12svh] scroll-mt-20 rounded-t-[clamp(28px,4vw,64px)] bg-bone px-5 pt-[clamp(40px,7vh,88px)] pb-[clamp(56px,9vh,110px)] text-ink shadow-[0_-30px_80px_-40px_rgb(14_23_38/0.25)] md:px-10"
    >
      <div className="mx-auto max-w-[1680px]">
        <div className="grid gap-4 md:grid-cols-12 md:items-end md:gap-8">
          <div className="md:col-span-8">
            <p data-reveal className="text-[12px] font-semibold tracking-[0.08em] text-paraiba-deep uppercase">
              {closing.eyebrow}
            </p>
            <h2 data-reveal style={{'--d': '80ms'} as CSSProperties} className="display mt-2 text-[clamp(38px,4.6vw,80px)] leading-[1]">
              <span className="uppercase">{closing.title[0]}</span> <em className="text-paraiba-deep">{closing.title[1]}</em>
            </h2>
          </div>
          <p data-reveal style={{'--d': '160ms'} as CSSProperties} className="max-w-[44ch] text-[15px] leading-[1.55] text-ink/60 md:col-span-4 md:justify-self-end">
            {closing.body}
          </p>
        </div>

        <ul className="mt-[clamp(20px,4vh,44px)] grid gap-6 md:grid-cols-3 md:gap-5">
          {products.map((p, i) => (
            <li key={p.id} data-reveal style={{'--d': `${i * 110}ms`} as CSSProperties} className="group">
              <div className="relative aspect-[5/3] overflow-hidden rounded-[20px] bg-stone">
                <img
                  src={p.image}
                  alt={p.caption}
                  loading="lazy"
                  className="h-full w-full object-cover transition-transform duration-[1400ms] ease-silk group-hover:scale-[1.06]"
                />
                <span className="absolute top-4 left-4 rounded-full bg-bone/90 px-3 py-1.5 text-[12px] font-semibold text-ink/70">Step {i + 1}</span>
              </div>
              <div className="mt-3 flex items-baseline justify-between gap-4">
                <p className="display text-[clamp(24px,2vw,34px)]">
                  {p.name[0]} <em className="text-paraiba-deep">{p.name[1]}</em>
                </p>
                <p className="label whitespace-nowrap text-ink/50">{p.meta}</p>
              </div>
              <p className="mt-1 text-[12.5px] text-ink/55">{p.subtitle}</p>
            </li>
          ))}
        </ul>

        {/* Supported countries */}
        <div id="countries" data-reveal className="mt-[clamp(48px,8vh,96px)]">
          <p className="label text-ink/45">Official rules built in for</p>
          <ul className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            {countries.map((c) => (
              <li
                key={c.code}
                className="rounded-[18px] border border-ink/10 bg-canvas px-4 py-4 transition-colors duration-500 hover:border-paraiba"
              >
                <p className="label text-ink/40">{c.code}</p>
                <p className="display mt-2 text-[28px]">{c.name}</p>
                <p className="mt-1 text-[12px] text-ink/55">{c.docs}</p>
              </li>
            ))}
          </ul>
        </div>

        {/* Pricing bar */}
        <div
          id="pricing"
          data-reveal
          className="mt-[clamp(40px,7vh,80px)] flex flex-col gap-6 rounded-[28px] bg-ink px-6 py-6 text-bone md:flex-row md:items-center md:justify-between md:px-10 md:py-7"
        >
          <div className="flex items-center gap-5">
            <span className="size-16 shrink-0 overflow-hidden rounded-[14px] bg-stone ring-2 ring-graphite">
              <img src={media('passport.webp')} alt="" className="h-full w-full object-cover" />
            </span>
            <div>
              <p className="label text-bone/45">{pricing.note}</p>
              <p className="display mt-1 text-[28px]">
                {pricing.title[0]} <em className="text-paraiba">{pricing.title[1]}</em>
              </p>
            </div>
          </div>
          <div className="flex items-center gap-5">
            <p className="display text-[36px] tabular-nums">{formatPrice(pricing.price)}</p>
            <a href={cta.href} className="glint label rounded-full bg-paraiba px-8 py-4 text-ink">
              <span className="relative z-10">{cta.label} →</span>
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}
