import {useState} from 'react';
import {REPO_URL} from './mode';

/**
 * The demo build's notice: this runs in the browser, isn't for official applications, and the
 * full system is on GitHub. `floating`: a slim strip fixed at the bottom (the homepage, whose
 * header is fixed at the top); otherwise a bar above the page's own header. The floating one
 * can be closed (for this visit).
 */
export function DemoBanner({floating = false}: {floating?: boolean}) {
  const [closed, setClosed] = useState(() => floating && sessionGet('photoone.demoBannerClosed') === '1');
  if (closed) return null;
  return (
    <div
      role="note"
      aria-label="Demo notice"
      className={
        floating
          ? 'fixed inset-x-2 bottom-2 z-50 mx-auto max-w-[760px] rounded-[14px] bg-ink/92 px-3 py-2 text-bone shadow-xl backdrop-blur-md sm:inset-x-4'
          : 'bg-ink px-4 py-1.5 text-bone md:px-8'
      }
    >
      <div className="mx-auto flex max-w-[1240px] flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] leading-snug">
        <span className="rounded-full bg-paraiba px-2 py-0.5 text-[10.5px] font-semibold tracking-[0.06em] text-ink uppercase">Demo</span>
        <span className="rounded-full border border-amber-300/70 px-2 py-0.5 text-[10.5px] font-semibold text-amber-200">Not for official applications</span>
        <span className="min-w-0 flex-1 basis-[240px] text-bone/75">
          Runs entirely in your browser — your photo never leaves your device. Full system (API, checks, payments, admin) on{' '}
          <a href={REPO_URL} target="_blank" rel="noreferrer" className="font-semibold text-pool underline underline-offset-2">
            GitHub
          </a>
          .
        </span>
        {floating && (
          <button
            type="button"
            aria-label="Hide the demo notice"
            onClick={() => {
              sessionSet('photoone.demoBannerClosed', '1');
              setClosed(true);
            }}
            className="grid size-8 place-items-center rounded-full text-[16px] text-bone/70 hover:bg-bone/10 hover:text-bone"
          >
            ×
          </button>
        )}
      </div>
    </div>
  );
}

function sessionGet(k: string): string | null {
  try {
    return sessionStorage.getItem(k);
  } catch {
    return null;
  }
}
function sessionSet(k: string, v: string) {
  try {
    sessionStorage.setItem(k, v);
  } catch {
    // storage disabled: closed until the page is left
  }
}
