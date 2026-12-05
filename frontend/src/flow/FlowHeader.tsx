import {brand} from '../content';

export const FLOW = ['Country & document', 'Take photo', 'Check', 'Pay & download'];

/**
 * Header of the customer flow pages: logo, the step pills (laptop) and a back link.
 * `current` is the 0-based index of the active step.
 */
export function FlowHeader({current, backHref, backLabel}: {current: number; backHref: string; backLabel: string}) {
  return (
    <header className="sticky top-0 z-30 border-b border-ink/8 bg-canvas">
      <div className="mx-auto flex h-16 max-w-[1240px] items-center justify-between gap-4 px-5 md:px-8">
        <a href="./index.html" className="display text-[22px] tracking-[0.06em]">
          {brand.name}
        </a>
        <ol className="flex gap-1.5 max-lg:hidden" aria-label="Progress">
          {FLOW.map((s, i) => (
            <li
              key={s}
              aria-current={i === current ? 'step' : undefined}
              className={`flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[12.5px] font-medium ${
                i === current ? 'bg-ink text-bone' : i < current ? 'bg-paraiba/12 text-paraiba-deep' : 'bg-ink/5 text-ink/45'
              }`}
            >
              <span
                className={`grid size-[18px] place-items-center rounded-full text-[10.5px] ${
                  i === current ? 'bg-paraiba text-white' : i < current ? 'bg-paraiba text-white' : 'bg-ink/10'
                }`}
              >
                {i < current ? '✓' : i + 1}
              </span>
              {s}
            </li>
          ))}
        </ol>
        <a href={backHref} className="inline-flex min-h-11 items-center text-[14px] font-medium text-ink/60 hover:text-ink">
          {backLabel}
        </a>
      </div>
    </header>
  );
}

/** "Step 2 of 4 · Take photo" — the progress on small screens, where the pills don't fit. */
export function FlowStepLine({current, className = ''}: {current: number; className?: string}) {
  return (
    <p className={`text-[13px] font-medium text-ink/50 lg:hidden ${className}`}>
      Step {current + 1} of {FLOW.length} · {FLOW[current]}
    </p>
  );
}
