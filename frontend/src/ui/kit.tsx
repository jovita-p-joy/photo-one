/** Small shared pieces for the flow and account pages (same look as the start and camera pages). */
import type {ReactNode} from 'react';
import {brand} from '../content';
import {FlowHeader, FlowStepLine} from '../flow/FlowHeader';

/** White glass panel, same family as the start page's cards. */
export function Panel({children, className = ''}: {children: ReactNode; className?: string}) {
  return <div className={`rounded-[22px] border border-white/70 bg-bone/70 shadow-[0_10px_40px_-20px_rgb(14_23_38/0.35)] backdrop-blur-xl ${className}`}>{children}</div>;
}

export function Spinner({className = 'size-5'}: {className?: string}) {
  return <span className={`inline-block shrink-0 animate-spin rounded-full border-[3px] border-paraiba border-t-transparent motion-reduce:animate-none ${className}`} aria-hidden />;
}

/** Button looks. Links and buttons share them, so "Retake photo" can be an <a>. */
export const btn = {
  primary: 'inline-flex min-h-13 items-center justify-center rounded-full bg-paraiba px-6 text-[15.5px] font-semibold text-ink transition-colors hover:bg-pool disabled:opacity-50',
  dark: 'inline-flex min-h-13 items-center justify-center rounded-full bg-ink px-6 text-[15.5px] font-semibold text-bone transition-colors hover:bg-ink-3 disabled:opacity-50',
  ghost: 'inline-flex min-h-12 items-center justify-center rounded-full border border-ink/15 bg-bone/80 px-5 text-[14.5px] font-semibold text-ink hover:border-ink/30 disabled:opacity-50',
};

/** A problem the customer can do something about: what happened, and a way forward. */
export function ErrorNote({message, onRetry, retryLabel = 'Try again', className = ''}: {message: string; onRetry?: () => void; retryLabel?: string; className?: string}) {
  return (
    <div role="alert" className={`flex flex-wrap items-center gap-x-4 gap-y-2 rounded-[16px] border border-amber-300/70 bg-amber-50 px-4 py-3 text-[14px] leading-[1.45] text-amber-950 ${className}`}>
      <span className="flex min-w-0 flex-1 gap-2">
        <span aria-hidden>⚠️</span>
        <span>{message}</span>
      </span>
      {onRetry && (
        <button type="button" onClick={onRetry} className="min-h-11 rounded-full bg-ink px-4 text-[13.5px] font-semibold text-bone">
          {retryLabel}
        </button>
      )}
    </div>
  );
}

/** Centred "loading" line for whole-page waits. */
export function Loading({text = 'Loading…'}: {text?: string}) {
  return (
    <p className="flex items-center justify-center gap-3 py-16 text-[15px] font-medium text-ink/70" role="status">
      <Spinner />
      {text}
    </p>
  );
}

/** Page frame for a step of the customer flow: the flow header and the step line on phones. */
export function FlowPage({step, backHref, backLabel, children, wide = false}: {step: number; backHref: string; backLabel: string; children: ReactNode; wide?: boolean}) {
  return (
    <div className="min-h-svh bg-canvas text-ink">
      <FlowHeader current={step} backHref={backHref} backLabel={backLabel} />
      <main className={`mx-auto px-4 pt-4 pb-12 sm:px-5 md:px-8 md:pt-6 ${wide ? 'max-w-[1240px]' : 'max-w-[980px]'}`}>
        <FlowStepLine current={step} className="mb-2" />
        {children}
      </main>
    </div>
  );
}

/** Page frame outside the flow (order, account, login…): logo + account links. */
export function SitePage({children, narrow = false}: {children: ReactNode; narrow?: boolean}) {
  return (
    <div className="min-h-svh bg-canvas text-ink">
      <header className="sticky top-0 z-30 border-b border-ink/8 bg-canvas">
        <div className="mx-auto flex h-16 max-w-[1240px] items-center justify-between gap-4 px-5 md:px-8">
          <a href="/" className="display text-[22px] tracking-[0.06em]">
            {brand.name}
          </a>
          <nav className="flex items-center gap-1 text-[14px] font-medium">
            <a href="/start.html" className="inline-flex min-h-11 items-center rounded-full px-3 text-ink/65 hover:text-ink">
              New photo
            </a>
            <a href="/account" className="inline-flex min-h-11 items-center rounded-full px-3 text-ink/65 hover:text-ink">
              My account
            </a>
          </nav>
        </div>
      </header>
      <main className={`mx-auto px-4 pt-6 pb-12 sm:px-5 md:px-8 md:pt-8 ${narrow ? 'max-w-[480px]' : 'max-w-[980px]'}`}>{children}</main>
    </div>
  );
}

/** "AED 35.00" from the API's "35.00". */
export function aed(amount: string | number): string {
  return new Intl.NumberFormat('en-AE', {style: 'currency', currency: 'AED'}).format(Number(amount));
}
