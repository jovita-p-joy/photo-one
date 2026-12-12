import type {CSSProperties} from 'react';
import {brand, footer} from '../content';
import {useReveals} from '../hooks/useReveals';

export function Footer() {
  const ref = useReveals<HTMLElement>();

  return (
    <footer id="help" ref={ref} className="relative overflow-hidden bg-ink px-5 pt-[clamp(64px,10vh,120px)] pb-8 text-bone md:px-10">
      <div className="mx-auto max-w-[1680px]">
        <div className="grid gap-10 md:grid-cols-12">
          <div data-reveal className="md:col-span-5">
            <p className="display text-[clamp(34px,3.6vw,56px)]">
              Questions? <em className="text-paraiba">Ask us</em>
            </p>
            <form className="mt-6 flex max-w-[440px] items-center border-b border-bone/25 pb-2" onSubmit={(e) => e.preventDefault()}>
              <input
                type="email"
                required
                placeholder="Your email — we reply within a day"
                aria-label="Email"
                className="flex-1 bg-transparent py-2 text-[14px] text-bone placeholder:text-bone/35 focus:outline-none"
              />
              <button type="submit" className="label text-bone/70 hover:text-paraiba">
                Send →
              </button>
            </form>
          </div>
          {footer.columns.map(([title, links], i) => (
            <div key={title} data-reveal style={{'--d': `${(i + 1) * 90}ms`} as CSSProperties} className="md:col-span-2 md:col-start-auto">
              <p className="label text-bone/40">{title}</p>
              <ul className="mt-4 space-y-2.5">
                {links.map((l) => (
                  <li key={l}>
                    <a href="#steps" className="text-[13.5px] text-bone/75 transition-colors hover:text-paraiba">
                      {l}
                    </a>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>

        <div className="mt-[clamp(48px,8vh,96px)] flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <span className="display text-[clamp(32px,3vw,44px)] tracking-[0.06em] text-bone">{brand.name}</span>
          <span className="text-[14px] text-bone/50">{brand.tagline}</span>
        </div>

        <div className="mt-8 flex flex-col gap-3 border-t border-bone/10 pt-6 text-[11.5px] text-bone/35 md:flex-row md:justify-between">
          <p>
            © 2026 {brand.name} · {brand.collection} ·{' '}
            {/* For the team: /admin sends anyone who isn't an admin to the login page. */}
            <a href="/admin" className="underline-offset-2 transition-colors hover:text-paraiba hover:underline">
              Staff login
            </a>
          </p>
          <p className="max-w-[60ch]">{footer.concept}</p>
        </div>
      </div>
    </footer>
  );
}
