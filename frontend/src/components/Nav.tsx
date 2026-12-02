import {brand, cta, nav} from '../content';

/**
 * Solid, slightly translucent top bar. Same look over the film, the light
 * sections and the dark footer, so nothing ever overlaps or splits.
 */
export function Nav() {
  return (
    <header className="fixed inset-x-0 top-0 z-40 border-b border-ink/8 bg-canvas text-ink">
      <div className="mx-auto flex h-16 max-w-[1680px] items-center justify-between px-5 md:h-20 md:px-10">
        <a href="#top" className="flex items-baseline gap-3" aria-label={`${brand.name} home`}>
          <span className="display text-[24px] tracking-[0.06em] md:text-[26px]">{brand.name}</span>
        </a>

        <nav className="flex items-center gap-8 max-md:hidden" aria-label="Primary">
          {nav.map(([label, href]) => (
            <a key={label} href={href} className="group relative text-[14px] font-medium text-ink/70 transition-colors hover:text-ink">
              {label}
              <span className="absolute -bottom-1 left-0 h-px w-full origin-right scale-x-0 bg-ink transition-transform duration-500 ease-silk group-hover:origin-left group-hover:scale-x-100" />
            </a>
          ))}
        </nav>

        <div className="flex items-center gap-5">
          <span className="h-4 w-px bg-ink/15 max-md:hidden" />
          <a href="#account" aria-label="Account" className="text-ink/70 hover:text-ink max-md:hidden">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.2">
              <circle cx="8" cy="5.2" r="2.7" />
              <path d="M2.8 14c.6-2.8 2.7-4.3 5.2-4.3s4.6 1.5 5.2 4.3" />
            </svg>
          </a>
          <a href={cta.href} className="rounded-full bg-ink px-5 py-2.5 text-[13px] font-semibold text-bone transition-colors hover:bg-graphite">
            {cta.label}
          </a>
        </div>
      </div>
    </header>
  );
}
