/** Small shared pieces of the admin pages, in the site's look (kit.tsx), a bit denser. */
import {useEffect, useRef, type ReactNode} from 'react';
import {Spinner} from '../ui/kit';
import {diff, show} from './diff';

/** Compact buttons: the site's shapes and colours, sized for desk work. */
export const sbtn = {
  primary: 'inline-flex min-h-10 items-center justify-center gap-2 rounded-full bg-paraiba px-4 text-[14px] font-semibold text-ink transition-colors hover:bg-pool disabled:opacity-50',
  dark: 'inline-flex min-h-10 items-center justify-center gap-2 rounded-full bg-ink px-4 text-[14px] font-semibold text-bone transition-colors hover:bg-ink-3 disabled:opacity-50',
  ghost: 'inline-flex min-h-10 items-center justify-center gap-2 rounded-full border border-ink/15 bg-bone/80 px-4 text-[14px] font-semibold text-ink hover:border-ink/30 disabled:opacity-50',
  danger: 'inline-flex min-h-10 items-center justify-center gap-2 rounded-full bg-red-700 px-4 text-[14px] font-semibold text-white hover:bg-red-800 disabled:opacity-50',
};

export const input = 'mt-1 h-10 w-full rounded-[10px] border border-ink/15 bg-bone px-3 text-[14.5px] text-ink focus:border-paraiba-deep focus:outline-none';
export const textarea = 'mt-1 w-full rounded-[10px] border border-ink/15 bg-bone px-3 py-2 text-[14.5px] text-ink focus:border-paraiba-deep focus:outline-none';
export const link = 'font-semibold text-paraiba-deep underline-offset-2 hover:underline';

export function Field({label, children, className = ''}: {label: string; children: ReactNode; className?: string}) {
  return (
    <label className={`block text-[12.5px] font-medium text-ink/65 ${className}`}>
      {label}
      {children}
    </label>
  );
}

export function H1({children, aside}: {children: ReactNode; aside?: ReactNode}) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <h1 className="display text-[clamp(30px,3.4vw,40px)] leading-[1.02]">{children}</h1>
      {aside}
    </div>
  );
}

export function H2({children}: {children: ReactNode}) {
  return <h2 className="mb-2 text-[12.5px] font-semibold tracking-wide text-ink/55 uppercase">{children}</h2>;
}

const TONE: Record<string, string> = {
  good: 'bg-pool/70 text-paraiba-deep',
  warn: 'bg-amber-100 text-amber-900',
  bad: 'bg-red-100 text-red-800',
  wait: 'bg-sky-100 text-sky-900',
  dim: 'bg-ink/8 text-ink/65',
};

export function Badge({tone, children}: {tone: keyof typeof TONE; children: ReactNode}) {
  return <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[12px] font-semibold whitespace-nowrap ${TONE[tone]}`}>{children}</span>;
}

const STATUS_TONE: Record<string, keyof typeof TONE> = {
  needs_review: 'warn',
  reupload_requested: 'bad',
  payment_failed: 'bad',
  paid: 'good',
  processing: 'wait',
  pending_payment: 'wait',
  ready_for_payment: 'wait',
  refunded: 'dim',
  cancelled: 'dim',
  draft: 'dim',
};

export function StatusBadge({status, released}: {status: string; released?: boolean}) {
  const text = status === 'paid' ? (released ? 'paid · released' : 'paid · held') : status.replace(/_/g, ' ');
  return <Badge tone={STATUS_TONE[status] ?? 'dim'}>{text}</Badge>;
}

export function VerdictBadge({verdict}: {verdict: string | null}) {
  if (!verdict) return <span className="text-ink/40">—</span>;
  return <Badge tone={verdict === 'pass' ? 'good' : verdict === 'warn' ? 'warn' : 'bad'}>{verdict.toUpperCase()}</Badge>;
}

export const when = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString('en-GB', {day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit'}) : '—';

/** Order ids are long UUIDs; the first 8 characters are enough to tell them apart (search finds them). */
export const shortId = (id: string) => id.slice(0, 8);

/** The table look: a panel that scrolls sideways on narrow screens. */
export function Table({children}: {children: ReactNode}) {
  return (
    <div className="overflow-x-auto rounded-[18px] border border-ink/10 bg-bone/70">
      <table className="w-full min-w-[720px] border-collapse text-left text-[14px] [&_td]:border-t [&_td]:border-ink/8 [&_td]:px-3 [&_td]:py-2.5 [&_th]:px-3 [&_th]:py-2.5 [&_th]:text-[12px] [&_th]:font-semibold [&_th]:tracking-wide [&_th]:text-ink/55 [&_th]:uppercase">
        {children}
      </table>
    </div>
  );
}

export function Busy({busy, children}: {busy: boolean; children: ReactNode}) {
  return (
    <>
      {busy && <Spinner className="size-4" />}
      {children}
    </>
  );
}

/** Lines of errors from the API (a 422 lists every field). */
export function Errors({lines}: {lines: string[] | null}) {
  if (!lines?.length) return null;
  return (
    <div role="alert" className="rounded-[14px] border border-red-200 bg-red-50 px-4 py-3 text-[13.5px] text-red-900">
      <ul className="list-disc space-y-0.5 pl-5">
        {lines.map((l, i) => (
          <li key={i} className="break-words">
            {l}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * "Are you sure?" with the native <dialog>: focus is trapped, Esc cancels.
 * `children` can hold extra inputs (a refund note).
 */
export function Confirm({open, title, children, confirmLabel, danger, busy, onConfirm, onCancel}: {
  open: boolean;
  title: string;
  children?: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        onCancel();
      }}
      className="m-auto w-[min(92vw,460px)] rounded-[22px] border border-white/70 bg-bone p-6 text-ink shadow-2xl backdrop:bg-ink/40"
    >
      <h2 className="display text-[28px] leading-[1.05]">{title}</h2>
      <div className="mt-3 space-y-3 text-[14.5px] text-ink/75">{children}</div>
      <div className="mt-5 flex justify-end gap-2">
        <button type="button" className={sbtn.ghost} onClick={onCancel}>
          Cancel
        </button>
        <button type="button" className={danger ? sbtn.danger : sbtn.dark} disabled={busy} onClick={onConfirm}>
          <Busy busy={!!busy}>{confirmLabel}</Busy>
        </button>
      </div>
    </dialog>
  );
}

/** Before/after of two JSON values, one line per changed path. */
export function JsonDiff({before, after}: {before: unknown; after: unknown}) {
  const changes = diff(before, after);
  if (!changes.length) return <p className="text-[13px] text-ink/55">No differences.</p>;
  return (
    <table className="w-full border-collapse font-mono text-[12px] leading-[1.5]">
      <tbody>
        {changes.map((c) => (
          <tr key={c.path} className="border-t border-ink/8 align-top">
            <td className="py-1 pr-3 break-all text-ink/70">{c.path || '(value)'}</td>
            <td className="py-1 pr-3 break-all">
              {c.kind !== 'added' && <span className="rounded bg-red-100 px-1 text-red-900 line-through decoration-red-900/40">{show(c.before)}</span>}
            </td>
            <td className="py-1 break-all">
              {c.kind !== 'removed' && <span className="rounded bg-pool/70 px-1 text-paraiba-deep">{show(c.after)}</span>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
