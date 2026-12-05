/**
 * Pieces shared by the review queue's cards and the order detail page: the photos (final
 * outputs WITHOUT watermark — admins only, through /api/admin/files with the admin session),
 * the debug image, the checks table, and the decision box (approve / reject / override / refund).
 */
import {useImperativeHandle, useRef, useState, type Ref} from 'react';
import {errorText} from '../api/client';
import {adminApi} from './api';
import type {AdminCheck, AdminFile, OrderDetail} from './types';
import {Badge, Busy, Confirm, Errors, H2, sbtn, textarea} from './ui';

// ------------------------------------------------------------------ photos

const FILE_LABEL: Record<string, string> = {
  processed: 'Final',
  print_sheet: 'Print sheet',
  original: 'Original upload',
  preview_watermarked: 'Customer preview',
};

export function Photos({detail}: {detail: OrderDetail}) {
  const images = detail.files.filter((f) => f.format !== 'pdf' && f.kind !== 'mask' && f.kind !== 'debug' && f.kind !== 'preview_watermarked');
  const order = ['processed', 'print_sheet', 'original'];
  images.sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind));
  const pdfs = detail.files.filter((f) => f.format === 'pdf');
  return (
    <div>
      <H2>Photos</H2>
      <div className="flex flex-wrap items-start gap-3">
        {images.map((f) => (
          <Thumb key={f.id} file={f} />
        ))}
        {detail.debug_image && (
          <figure className="w-full max-w-[460px]">
            <a href={detail.debug_image} target="_blank" rel="noreferrer">
              <img src={detail.debug_image} alt="Debug image" loading="lazy" className="max-h-[340px] w-full rounded-[12px] border border-ink/10 bg-white object-contain" />
            </a>
            <figcaption className="mt-1 text-[12px] text-ink/60">Debug: what the checks measured (click to open full size)</figcaption>
          </figure>
        )}
        {!images.length && !detail.debug_image && <p className="text-[13.5px] text-ink/55">No photos for this attempt yet.</p>}
      </div>
      {pdfs.map((f) => (
        <a key={f.id} href={f.url} target="_blank" rel="noreferrer" className="mt-2 mr-3 inline-block text-[13px] font-semibold text-paraiba-deep hover:underline">
          Print sheet (PDF) ↗
        </a>
      ))}
    </div>
  );
}

function Thumb({file}: {file: AdminFile}) {
  const size = file.width_px ? `${file.width_px}×${file.height_px}` : '';
  return (
    <figure className="w-[150px]">
      <a href={file.url} target="_blank" rel="noreferrer">
        <img
          src={file.url}
          alt={`${FILE_LABEL[file.kind] ?? file.kind} ${file.output_id ?? ''}`}
          loading="lazy"
          className="h-[200px] w-full rounded-[12px] border border-ink/10 bg-white object-contain"
        />
      </a>
      <figcaption className="mt-1 text-[12px] leading-tight text-ink/60">
        <span className="font-semibold text-ink/80">{FILE_LABEL[file.kind] ?? file.kind}</span> {file.kind === 'processed' ? file.output_id : ''} · {file.format}
        <br />
        {size}
        {file.size_kb ? ` · ${file.size_kb} KB` : ''}
      </figcaption>
    </figure>
  );
}

// ------------------------------------------------------------------ checks

/** 31.456 -> "31.46", [50, 69] -> "50 – 69", {smile: 0.78} -> "smile 0.78" (one line each), null -> "—". */
export function fmt(v: unknown): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'number') return String(Math.round(v * 100) / 100);
  if (Array.isArray(v)) return v.length === 2 ? `${fmt(v[0])} – ${fmt(v[1])}` : v.map(fmt).join(', ');
  if (typeof v === 'object') return Object.entries(v).map(([k, x]) => `${k} ${fmt(x)}`).join('\n');
  return String(v);
}

export function ChecksTable({checks}: {checks: AdminCheck[]}) {
  const [showAll, setShowAll] = useState(false);
  if (!checks.length) return <p className="text-[13.5px] text-ink/55">No check results stored.</p>;
  // Problems first, so the reviewer sees why the photo is here without scrolling; the passed
  // checks are folded away until asked for (they can be 20+ rows).
  const rank = {fail: 0, warn: 1, pass: 2} as const;
  const problems = checks.filter((c) => c.level !== 'pass').length;
  const sorted = [...checks].sort((a, b) => rank[a.level] - rank[b.level]).filter((c) => showAll || !problems || c.level !== 'pass');
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[560px] border-collapse text-left text-[13px]">
        <thead>
          <tr className="text-[11.5px] tracking-wide text-ink/50 uppercase">
            <th className="py-1.5 pr-3 font-semibold">Check</th>
            <th className="py-1.5 pr-3 font-semibold">Result</th>
            <th className="py-1.5 pr-3 font-semibold">Value</th>
            <th className="py-1.5 pr-3 font-semibold">Threshold</th>
            <th className="py-1.5 font-semibold">Message to customer</th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((c, i) => (
            // the same id can appear twice (photo check and output verification): key by position
            <tr key={`${c.id}-${i}`} className={`border-t border-ink/8 align-top ${c.level === 'fail' ? 'bg-red-50/70' : c.level === 'warn' ? 'bg-amber-50/70' : ''}`}>
              <td className="py-1.5 pr-3 font-mono text-[12px]">{c.id}</td>
              <td className="py-1.5 pr-3">
                <Badge tone={c.level === 'pass' ? 'good' : c.level === 'warn' ? 'warn' : 'bad'}>{c.level}</Badge>
              </td>
              <td className="py-1.5 pr-3 font-mono text-[12px] whitespace-pre-line">{fmt(c.value)}</td>
              <td className="py-1.5 pr-3 font-mono text-[12px] whitespace-pre-line">{fmt(c.threshold)}</td>
              <td className="py-1.5 text-ink/75">{c.level === 'pass' ? <span className="text-ink/35">—</span> : c.message_for_user}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {problems > 0 && problems < checks.length && (
        <button type="button" onClick={() => setShowAll(!showAll)} className="mt-2 text-[13px] font-semibold text-paraiba-deep hover:underline">
          {showAll ? 'Hide passed checks' : `Show all ${checks.length} checks (${checks.length - problems} passed)`}
        </button>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ decisions

export type DecisionHandle = {approve: () => void; startReject: () => void};

/** What an admin may do with the order now (the API checks the same again). */
export function allowed(d: OrderDetail) {
  const s = d.order.status;
  const paid = d.payments.some((p) => p.status === 'completed' && !p.needs_refund);
  return {
    approve: s === 'needs_review',
    override: d.can_override_fail,
    reject: s === 'needs_review' || s === 'ready_for_payment',
    refund: paid && ['paid', 'needs_review', 'reupload_requested'].includes(s),
    extraRefunds: d.payments.filter((p) => p.needs_refund && p.status === 'completed'),
  };
}

/**
 * Approve (note optional) / reject (note required) / override a FAIL (note required) /
 * mock refund (confirm). `onDone` gets the API's answer so the caller can reload or move on.
 * The review queue drives approve / reject from the keyboard through `ref`.
 */
export function Decision({detail, onDone, ref}: {detail: OrderDetail; onDone: (what: string) => void; ref?: Ref<DecisionHandle>}) {
  const can = allowed(detail);
  const id = detail.order.id;
  const [note, setNote] = useState('');
  const [mode, setMode] = useState<'approve' | 'reject'>('approve');
  const [busy, setBusy] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[] | null>(null);
  const [confirm, setConfirm] = useState<null | {kind: 'refund'} | {kind: 'extra'; paymentId: string; amount: string}>(null);
  const noteRef = useRef<HTMLTextAreaElement>(null);

  async function post(what: string, path: string, body: unknown) {
    setBusy(what);
    setErrors(null);
    try {
      await adminApi(path, {method: 'POST', body});
      setConfirm(null);
      setNote('');
      onDone(what);
    } catch (e) {
      setErrors([errorText(e)]);
    } finally {
      setBusy(null);
    }
  }

  const approve = () => {
    if (!can.approve || busy) return;
    void post('approved', `/api/admin/orders/${id}/approve`, {note: note.trim()});
  };
  const reject = () => {
    if (!can.reject || busy) return;
    if (!note.trim()) {
      setMode('reject');
      setErrors(['Write a note for the customer: it goes into the retake email.']);
      noteRef.current?.focus();
      return;
    }
    void post('rejected', `/api/admin/orders/${id}/reject`, {note: note.trim()});
  };
  const override = () => {
    if (!note.trim()) {
      setErrors(['A note is required to override a failed photo: say why it is acceptable.']);
      noteRef.current?.focus();
      return;
    }
    void post('overridden', `/api/admin/orders/${id}/approve`, {note: note.trim()});
  };

  useImperativeHandle(ref, () => ({
    approve,
    startReject: () => {
      if (!can.reject) return;
      setMode('reject');
      // after the re-render, so the R typed to get here is not typed into the note
      setTimeout(() => noteRef.current?.focus(), 0);
    },
  }));

  const nothing = !can.approve && !can.reject && !can.override && !can.refund && !can.extraRefunds.length;
  if (nothing) return <p className="text-[13.5px] text-ink/55">No action possible in this status.</p>;

  return (
    <div className="space-y-3">
      {(can.approve || can.reject || can.override) && (
        <>
          <label className="block text-[12.5px] font-medium text-ink/65">
            {can.override ? 'Why is this failed photo acceptable? (required)' : mode === 'reject' ? 'Note for the customer (required to reject)' : 'Note (optional when approving)'}
            <textarea
              ref={noteRef}
              rows={2}
              value={note}
              maxLength={2000}
              onChange={(e) => setNote(e.target.value)}
              onKeyDown={(e) => {
                // Ctrl+Enter sends the decision the note is for.
                if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                  e.preventDefault();
                  if (can.override) override();
                  else if (mode === 'reject') reject();
                  else approve();
                }
                if (e.key === 'Escape') (e.target as HTMLTextAreaElement).blur();
              }}
              className={textarea}
              data-testid="decision-note"
            />
          </label>
          <div className="flex flex-wrap gap-2">
            {can.approve && (
              <button type="button" className={sbtn.primary} disabled={!!busy} onClick={approve}>
                <Busy busy={busy === 'approved'}>Approve &amp; release</Busy>
              </button>
            )}
            {can.override && (
              <button type="button" className={sbtn.primary} disabled={!!busy || !note.trim()} onClick={override}>
                <Busy busy={busy === 'overridden'}>Override fail &amp; reprocess</Busy>
              </button>
            )}
            {can.reject && (
              <button
                type="button"
                className={mode === 'reject' ? sbtn.danger : sbtn.ghost}
                disabled={!!busy || (mode === 'reject' && !note.trim())}
                onClick={() => (mode === 'reject' ? reject() : (setMode('reject'), noteRef.current?.focus()))}
              >
                <Busy busy={busy === 'rejected'}>{mode === 'reject' ? 'Reject: ask for a retake' : 'Reject…'}</Busy>
              </button>
            )}
          </div>
        </>
      )}
      {(can.refund || can.extraRefunds.length > 0) && (
        <div className="flex flex-wrap gap-2 border-t border-ink/8 pt-3">
          {can.refund && (
            <button type="button" className={sbtn.ghost} onClick={() => setConfirm({kind: 'refund'})}>
              Refund order (mock)…
            </button>
          )}
          {can.extraRefunds.map((p) => (
            <button key={p.id} type="button" className={sbtn.ghost} onClick={() => setConfirm({kind: 'extra', paymentId: p.id, amount: p.amount_aed})}>
              Refund extra payment AED {p.amount_aed}…
            </button>
          ))}
        </div>
      )}
      <Errors lines={errors} />
      <Confirm
        open={!!confirm}
        danger
        busy={busy === 'refunded'}
        title={confirm?.kind === 'extra' ? 'Refund the extra payment?' : 'Refund this order?'}
        confirmLabel="Refund"
        onCancel={() => setConfirm(null)}
        onConfirm={() =>
          confirm?.kind === 'extra'
            ? void post('refunded', `/api/admin/payments/${confirm.paymentId}/refund`, {note: note.trim()})
            : void post('refunded', `/api/admin/orders/${id}/refund`, {note: note.trim()})
        }
      >
        {confirm?.kind === 'extra' ? (
          <p>AED {confirm.amount} was paid but not applied to the order. It goes back to the customer; the order is not changed.</p>
        ) : (
          <p>
            The customer gets AED {detail.order.amount_due_aed} back, the download links stop working and the reward points of this order are reversed. This is the
            payment provider’s test mode: no real money moves.
          </p>
        )}
        <label className="block text-[12.5px] font-medium text-ink/65">
          Note (optional, kept in the audit log)
          <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} className={textarea} />
        </label>
        <Errors lines={errors} />
      </Confirm>
    </div>
  );
}
