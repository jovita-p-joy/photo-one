import type {ReactNode} from 'react';
import {brand} from '../content';
import {DemoBanner} from './DemoBanner';
import {DEMO, REPO_URL} from './mode';

/**
 * In the demo build, a page that needs the server (payment, accounts, orders, the server's
 * check page, admin) shows this friendly note instead of failing on its API calls.
 * Use: mount(serverOnly('Payment', <PayPage />)).
 */
export function serverOnly(what: string, page: ReactNode): ReactNode {
  return DEMO ? <FullVersionOnly what={what} /> : page;
}

function FullVersionOnly({what}: {what: string}) {
  return (
    <div className="min-h-svh bg-canvas text-ink">
      <DemoBanner />
      <header className="border-b border-ink/8">
        <div className="mx-auto flex h-16 max-w-[1240px] items-center justify-between px-5 md:px-8">
          <a href="/" className="display text-[22px] tracking-[0.06em]">
            {brand.name}
          </a>
          <a href="/" className="inline-flex min-h-11 items-center text-[14px] font-medium text-ink/60 hover:text-ink">
            ← Home
          </a>
        </div>
      </header>
      <main className="mx-auto max-w-[560px] px-5 pt-12 pb-16 text-center">
        <p className="text-[12px] font-semibold tracking-[0.08em] text-paraiba-deep uppercase">{what}</p>
        <h1 className="display mt-2 text-[clamp(34px,6vw,48px)] leading-[1.05]">
          Available in the <em className="text-paraiba-deep">full version</em>
        </h1>
        <p className="mt-3 text-[15px] leading-[1.55] text-ink/65">
          This demo runs entirely in your browser, with no server. {what} needs the Photo One server (API, database, payments), which is in the full
          system on GitHub.
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-2">
          <a href="/start.html" className="inline-flex h-12 items-center rounded-full bg-ink px-6 text-[15px] font-semibold text-bone">
            Make a photo in the demo →
          </a>
          <a href={REPO_URL} target="_blank" rel="noreferrer" className="inline-flex h-12 items-center rounded-full border border-ink/15 bg-bone/70 px-6 text-[15px] font-semibold">
            See it on GitHub
          </a>
        </div>
      </main>
    </div>
  );
}

/** A page with the demo bar above it in the demo build (the page itself unchanged). */
export function withDemoBar(page: ReactNode, floating = false): ReactNode {
  return DEMO ? (
    <>
      {!floating && <DemoBanner />}
      {page}
      {floating && <DemoBanner floating />}
    </>
  ) : (
    page
  );
}
