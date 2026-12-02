import {type Ref} from 'react';
import {cta, products, type Step} from '../content';

type Props = {product: Step; index: number; ref?: Ref<HTMLElement>};

/**
 * Detailed step card. Slides in from the left while the film pauses on a step
 * (desktop: a full-height panel below the top bar; phones: a bottom sheet).
 * The Stage drives `transform` and the `[data-k]` stagger directly.
 */
export function StepCard({product, index, ref}: Props) {
  return (
    <aside
      ref={ref}
      aria-label={`Step ${index + 1}: ${product.guide.title}`}
      style={{visibility: 'hidden'}}
      className="absolute z-30 flex flex-col bg-bone text-ink shadow-[0_30px_80px_-30px_rgb(14_23_38/0.35)] will-change-transform
        max-md:inset-x-0 max-md:bottom-0 max-md:max-h-[64svh] max-md:rounded-t-[24px] max-md:px-5 max-md:pt-5 max-md:pb-5
        md:top-20 md:bottom-0 md:left-0 md:w-[clamp(380px,34vw,540px)] md:rounded-tr-[28px] md:px-[clamp(24px,2.6vw,44px)] md:py-[clamp(18px,3.2vh,40px)]"
    >
      <p data-k className="text-[13px] font-semibold text-ink/45">
        Step {index + 1} of {products.length}
      </p>
      <p data-k className="mt-[clamp(6px,1.4vh,14px)] text-[12px] font-semibold tracking-[0.08em] text-paraiba-deep uppercase">
        {product.eyebrow.split('·')[1]?.trim() ?? product.eyebrow}
      </p>
      <h3 data-k className="display mt-1 text-[clamp(34px,3.4vw,58px)] leading-[0.95]">
        {product.name[0]} <em className="text-paraiba-deep">{product.name[1]}</em>
      </h3>
      <p data-k className="mt-[clamp(6px,1.2vh,12px)] text-[14px] font-medium text-ink/70">
        {product.subtitle}
      </p>
      <p data-k className="mt-2 text-[14px] leading-[1.55] text-ink/60 max-md:line-clamp-2 [@media(max-height:760px)]:line-clamp-2">
        {product.description}
      </p>

      <figure data-k className="relative mt-[clamp(10px,2vh,20px)] aspect-[5/3] w-full shrink overflow-hidden rounded-[18px] bg-stone max-md:hidden">
        <img src={product.image} alt={product.caption} className="absolute inset-0 h-full w-full object-cover" />
        <figcaption className="absolute bottom-3 left-3 rounded-full bg-bone/90 px-3 py-1.5 text-[12px] font-medium text-ink/70">{product.caption}</figcaption>
      </figure>

      <dl data-k className="mt-[clamp(10px,2vh,18px)] grid grid-cols-3 gap-3 border-t border-ink/10 pt-3">
        {product.specs.map(([k, v]) => (
          <div key={k}>
            <dt className="text-[12px] text-ink/45">{k}</dt>
            <dd className="mt-0.5 text-[13px] font-medium">{v}</dd>
          </div>
        ))}
      </dl>

      <a
        data-k
        href={cta.href}
        className="glint mt-[clamp(12px,2.2vh,22px)] flex h-12 w-full shrink-0 items-center justify-center rounded-full bg-ink text-[14px] font-semibold text-bone transition-colors duration-300 hover:bg-graphite"
      >
        <span className="relative z-10">{cta.label} →</span>
      </a>
    </aside>
  );
}
