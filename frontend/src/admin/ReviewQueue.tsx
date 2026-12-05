/**
 * Review queue: one card per order waiting for an admin (paid WARN photos, payments to refund),
 * oldest first. Keyboard: J / K next / previous card, A approve, R reject (focuses the note;
 * Ctrl+Enter sends). Keys are ignored while typing in a field.
 */
import {useCallback, useEffect, useRef, useState} from 'react';
import {errorText} from '../api/client';
import {aed, ErrorNote, Loading, Panel} from '../ui/kit';
import {adminApi} from './api';
import {ChecksTable, Decision, Photos, type DecisionHandle} from './OrderPanels';
import type {OrderDetail, OrderList, OrderRow} from './types';
import {Badge, H1, link, shortId, StatusBadge, VerdictBadge, when} from './ui';

export function ReviewQueue() {
  const [rows, setRows] = useState<OrderRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [current, setCurrent] = useState(0);
  const [flash, setFlash] = useState<string | null>(null);
  const handles = useRef(new Map<string, DecisionHandle>());
  // Scroll only after J/K, so the page opens at the top (title and shortcut legend visible).
  const moved = useRef(false);

  const load = useCallback(() => {
    setError(null);
    adminApi<OrderList>('/api/admin/review-queue')
      .then((l) => setRows(l.items))
      .catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  // keep the current card in range and on screen
  const count = rows?.length ?? 0;
  useEffect(() => {
    if (current >= count && count > 0) setCurrent(count - 1);
  }, [count, current]);
  useEffect(() => {
    const id = rows?.[current]?.id;
    if (id && moved.current) document.getElementById(`card-${id}`)?.scrollIntoView({block: 'start', behavior: 'smooth'});
  }, [current, rows]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement;
      if (e.ctrlKey || e.metaKey || e.altKey || t.closest('input, textarea, select, [contenteditable], dialog')) return;
      const key = e.key.toLowerCase();
      const id = rows?.[current]?.id;
      if (key === 'j' || key === 'k') moved.current = true;
      if (key === 'j') setCurrent((c) => Math.min(c + 1, Math.max(count - 1, 0)));
      else if (key === 'k') setCurrent((c) => Math.max(c - 1, 0));
      else if (key === 'a' && id) handles.current.get(id)?.approve();
      else if (key === 'r' && id) {
        e.preventDefault(); // don't type the "r" into the note that gets focus
        handles.current.get(id)?.startReject();
      } else return;
      e.preventDefault();
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [rows, current, count]);

  function decided(row: OrderRow, what: string) {
    setFlash(`Order ${shortId(row.id)} ${what}.`);
    setRows((rs) => rs?.filter((r) => r.id !== row.id) ?? null);
    // A refund of an extra payment may leave the order in the queue for another reason: re-read it.
    if (what === 'refunded') load();
  }

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!rows) return <Loading />;

  return (
    <>
      <H1
        aside={
          <p className="text-[13px] text-ink/60" aria-label="Keyboard shortcuts">
            <Kbd>J</Kbd>/<Kbd>K</Kbd> next/previous · <Kbd>A</Kbd> approve · <Kbd>R</Kbd> reject · <Kbd>Ctrl</Kbd>+<Kbd>Enter</Kbd> send note
          </p>
        }
      >
        Review queue <span className="text-ink/40">({rows.length})</span>
      </H1>
      {flash && (
        <p role="status" className="mb-4 rounded-[14px] bg-pool/60 px-4 py-2.5 text-[14px] font-medium text-paraiba-deep">
          {flash}
        </p>
      )}
      {rows.length === 0 ? (
        <Panel className="p-10 text-center">
          <p className="display text-[30px]">Nothing to review.</p>
          <p className="mt-1 text-[14px] text-ink/60">New paid WARN orders show up here.</p>
        </Panel>
      ) : (
        <div className="space-y-5">
          {rows.map((row, i) => (
            <ReviewCard
              key={row.id}
              row={row}
              active={i === current}
              onFocus={() => setCurrent(i)}
              onDone={(what) => decided(row, what)}
              handleRef={(h) => (h ? handles.current.set(row.id, h) : handles.current.delete(row.id))}
            />
          ))}
        </div>
      )}
    </>
  );
}

function Kbd({children}: {children: string}) {
  return <kbd className="rounded-[6px] border border-ink/20 bg-bone px-1.5 py-0.5 font-mono text-[11px] text-ink">{children}</kbd>;
}

function ReviewCard({row, active, onFocus, onDone, handleRef}: {
  row: OrderRow;
  active: boolean;
  onFocus: () => void;
  onDone: (what: string) => void;
  handleRef: (h: DecisionHandle | null) => void;
}) {
  const [detail, setDetail] = useState<OrderDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [visible, setVisible] = useState(active);
  const el = useRef<HTMLElement>(null);

  // Load the details when the card comes near the screen (queues can be long).
  useEffect(() => {
    if (visible || !el.current) return;
    const io = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && setVisible(true), {rootMargin: '400px'});
    io.observe(el.current);
    return () => io.disconnect();
  }, [visible]);
  useEffect(() => {
    if (active) setVisible(true);
  }, [active]);

  const load = useCallback(() => {
    setError(null);
    adminApi<OrderDetail>(`/api/admin/orders/${row.id}`)
      .then(setDetail)
      .catch((e) => setError(errorText(e)));
  }, [row.id]);
  useEffect(() => {
    if (visible && !detail) load();
  }, [visible, detail, load]);

  return (
    <article
      id={`card-${row.id}`}
      ref={el}
      onClickCapture={onFocus}
      onFocusCapture={onFocus}
      data-testid="review-card"
      data-order-id={row.id}
      data-current={active || undefined}
      className={`scroll-mt-32 rounded-[22px] border bg-bone/70 p-5 shadow-[0_10px_40px_-20px_rgb(14_23_38/0.35)] transition-[border-color,box-shadow] md:p-6 ${active ? 'border-paraiba ring-2 ring-paraiba/40' : 'border-white/70'}`}
    >
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <a href={`#/orders/${row.id}`} className={`${link} font-mono text-[14px]`}>
          {shortId(row.id)}
        </a>
        <StatusBadge status={row.status} released={!!row.released_at} />
        <VerdictBadge verdict={row.verdict} />
        {row.needs_refund && <Badge tone="bad">payment to refund</Badge>}
        <span className="text-[13.5px] text-ink/70">{row.document_name}</span>
        <span className="ml-auto text-[13px] text-ink/55">
          {row.customer_email}
          {row.customer_is_guest ? ' (guest)' : ''} · {aed(row.amount_due_aed)} · paid {when(row.paid_at)}
        </span>
      </header>
      <div className="mt-4">
        {error ? (
          <ErrorNote message={error} onRetry={load} />
        ) : !detail ? (
          <Loading text="Loading the photo and checks…" />
        ) : (
          <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
            <div className="min-w-0 space-y-5">
              <Photos detail={detail} />
              <div>
                <h3 className="mb-1 text-[12.5px] font-semibold tracking-wide text-ink/55 uppercase">Checks</h3>
                <ChecksTable checks={detail.checks} />
              </div>
            </div>
            <div className="lg:sticky lg:top-32 lg:self-start">
              <h3 className="mb-2 text-[12.5px] font-semibold tracking-wide text-ink/55 uppercase">Decision</h3>
              <Decision detail={detail} onDone={onDone} ref={handleRef} />
            </div>
          </div>
        )}
      </div>
    </article>
  );
}
