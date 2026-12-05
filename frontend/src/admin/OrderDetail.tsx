/** One order, everything about it: photos, checks, decisions, payments, emails, history. */
import {useCallback, useEffect, useState, type ReactNode} from 'react';
import {errorText} from '../api/client';
import {aed, ErrorNote, Loading, Panel} from '../ui/kit';
import {adminApi} from './api';
import {href} from './hash';
import {ChecksTable, Decision, Photos} from './OrderPanels';
import type {OrderDetail} from './types';
import {Badge, H2, link, StatusBadge, VerdictBadge, when} from './ui';

export function OrderDetailPage({id}: {id: string}) {
  const [d, setD] = useState<OrderDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    adminApi<OrderDetail>(`/api/admin/orders/${id}`)
      .then(setD)
      .catch((e) => setError(errorText(e)));
  }, [id]);
  useEffect(load, [load]);

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!d) return <Loading />;
  const o = d.order;

  return (
    <>
      <a href="#/orders" className="text-[13.5px] font-semibold text-ink/60 hover:text-ink">
        ← Orders
      </a>
      <div className="mt-2 mb-5 flex flex-wrap items-center gap-3">
        <h1 className="display text-[clamp(28px,3.2vw,38px)] leading-none">Order</h1>
        <code className="rounded-[8px] bg-ink/5 px-2 py-1 text-[13px]" data-testid="order-id">
          {o.id}
        </code>
        <StatusBadge status={o.status} released={!!o.released_at} />
        <VerdictBadge verdict={o.verdict} />
        {o.needs_refund && <Badge tone="bad">payment to refund</Badge>}
      </div>
      {flash && (
        <p role="status" className="mb-4 rounded-[14px] bg-pool/60 px-4 py-2.5 text-[14px] font-medium text-paraiba-deep">
          {flash}
        </p>
      )}

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_360px] lg:items-start">
        <div className="min-w-0 space-y-5">
          <Panel className="p-5">
            <Photos detail={d} />
          </Panel>
          <Panel className="p-5">
            <H2>Checks {d.attempt ? `(attempt ${d.attempt})` : ''}</H2>
            <ChecksTable checks={d.checks} />
            {d.approved && (
              <p className="mt-3 text-[13px] text-ink/65">
                FAIL overridden by an admin on {when(d.approved.at)}.
              </p>
            )}
          </Panel>
          <Panel className="p-5">
            <H2>Payments</H2>
            <List
              empty="No payments yet."
              rows={d.payments.map((p) => [
                when(p.created_at),
                `AED ${p.amount_aed}${p.points_redeemed ? ` + ${p.points_redeemed} pts` : ''}`,
                <Badge key="s" tone={p.status === 'completed' ? 'good' : p.status === 'refunded' ? 'dim' : 'wait'}>
                  {p.status}
                </Badge>,
                `${p.provider}${p.is_test ? ' (test)' : ''}${p.needs_refund ? ' · not applied: refund it' : ''}`,
              ])}
            />
          </Panel>
          <div className="grid gap-5 md:grid-cols-2">
            <Panel className="p-5">
              <H2>Reviews</H2>
              <List empty="No reviews." rows={d.reviews.map((r) => [when(r.created_at), r.decision, r.note || '—'])} />
            </Panel>
            <Panel className="p-5">
              <H2>Emails</H2>
              <List empty="No emails." rows={d.emails.map((e) => [when(e.created_at), e.template, e.status + (e.error ? `: ${e.error}` : '')])} />
            </Panel>
          </div>
          {d.points.length > 0 && (
            <Panel className="p-5">
              <H2>Reward points</H2>
              <List empty="" rows={d.points.map((p) => [when(p.created_at), p.reason, `${p.delta > 0 ? '+' : ''}${p.delta}`])} />
            </Panel>
          )}
        </div>

        <div className="space-y-5 lg:sticky lg:top-32">
          <Panel className="p-5">
            <H2>Order</H2>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-[13.5px]">
              <Row k="Customer">
                {o.customer_email}
                {o.customer_is_guest && <span className="text-ink/45"> (guest)</span>}
              </Row>
              <Row k="Document">
                <a className={link} href={`#/rules/${o.document_slug}`}>
                  {o.document_name}
                </a>{' '}
                <span className="text-ink/45">v{d.rule_version}</span>
              </Row>
              {d.subject && <Row k="Subject">{d.subject}</Row>}
              <Row k="Price">{aed(o.price_aed)}</Row>
              <Row k="Due">
                {aed(o.amount_due_aed)}
                {o.points_redeemed ? ` (${o.points_redeemed} pts used)` : ''}
              </Row>
              <Row k="Created">{when(o.created_at)}</Row>
              <Row k="Paid">{when(o.paid_at)}</Row>
              <Row k="Released">{when(o.released_at)}</Row>
            </dl>
            <a href={href('audit', {target_type: 'order', target_id: o.id})} className={`${link} mt-3 inline-block text-[13px]`}>
              Audit log for this order →
            </a>
          </Panel>
          <Panel className="p-5">
            <H2>Actions</H2>
            <Decision
              detail={d}
              onDone={(what) => {
                setFlash(what === 'overridden' ? 'Override saved: the photo is being processed again, then the customer can pay.' : `Order ${what}.`);
                load();
              }}
            />
          </Panel>
        </div>
      </div>
    </>
  );
}

function Row({k, children}: {k: string; children: ReactNode}) {
  return (
    <>
      <dt className="text-ink/55">{k}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  );
}

function List({rows, empty}: {rows: ReactNode[][]; empty: string}) {
  if (!rows.length) return <p className="text-[13.5px] text-ink/55">{empty}</p>;
  return (
    <ul className="space-y-1.5 text-[13.5px]">
      {rows.map((cells, i) => (
        <li key={i} className="flex flex-wrap items-center gap-x-3 gap-y-0.5 border-t border-ink/8 pt-1.5 first:border-0 first:pt-0">
          {cells.map((c, j) => (
            <span key={j} className={j === 0 ? 'w-[110px] shrink-0 text-ink/55' : ''}>
              {c}
            </span>
          ))}
        </li>
      ))}
    </ul>
  );
}
