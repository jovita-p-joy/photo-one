/** Orders: filters (kept in the URL hash, so the dashboard can link here), search, table, pages. */
import {useEffect, useState} from 'react';
import {errorText} from '../api/client';
import {aed, ErrorNote, Loading} from '../ui/kit';
import {adminApi, qs, tzOffset} from './api';
import {href, replaceHash} from './hash';
import {ORDER_STATUSES, type DocumentRow, type OrderList} from './types';
import {Field, H1, input, link, sbtn, shortId, StatusBadge, Table, VerdictBadge, when} from './ui';

const PAGE = 50;
const FILTERS = ['q', 'status', 'verdict', 'document', 'date_from', 'date_to'] as const;

export function OrdersPage({params}: {params: URLSearchParams}) {
  const f = Object.fromEntries(FILTERS.map((k) => [k, params.get(k) ?? ''])) as Record<(typeof FILTERS)[number], string>;
  const page = Math.max(0, Number(params.get('page') ?? 0) || 0);
  const [list, setList] = useState<OrderList | null>(null);
  const [docs, setDocs] = useState<DocumentRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState(f.q);

  function setFilter(changes: Partial<Record<(typeof FILTERS)[number], string>>) {
    replaceHash(href('orders', {...f, ...changes})); // a filter change goes back to page 1
  }

  // Search box: wait until typing pauses before asking the API.
  useEffect(() => {
    if (search === f.q) return;
    const t = setTimeout(() => setFilter({q: search.trim()}), 300);
    return () => clearTimeout(t);
  }, [search]);

  useEffect(() => {
    adminApi<DocumentRow[]>('/api/admin/documents').then(setDocs).catch(() => undefined);
  }, []);

  const key = params.toString();
  useEffect(() => {
    const ctl = new AbortController();
    setError(null);
    adminApi<OrderList>(`/api/admin/orders${qs({...f, limit: PAGE, offset: page * PAGE, tz_offset_min: tzOffset()})}`, {signal: ctl.signal})
      .then(setList)
      .catch((e) => (e as Error).name !== 'AbortError' && setError(errorText(e)));
    return () => ctl.abort();
  }, [key]);

  const active = FILTERS.some((k) => f[k]);
  const pages = list ? Math.ceil(list.total / PAGE) : 0;

  return (
    <>
      <H1 aside={list && <span className="text-[14px] text-ink/55">{list.total} orders</span>}>Orders</H1>
      <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(220px,1.6fr)_repeat(5,minmax(0,1fr))]">
        <Field label="Search: order id or email">
          <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="e.g. 3f2a91c0 or name@" className={input} />
        </Field>
        <Field label="Status">
          <select value={f.status} onChange={(e) => setFilter({status: e.target.value})} className={input}>
            <option value="">Any</option>
            {ORDER_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s.replace(/_/g, ' ')}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Verdict">
          <select value={f.verdict} onChange={(e) => setFilter({verdict: e.target.value})} className={input}>
            <option value="">Any</option>
            <option value="pass">pass</option>
            <option value="warn">warn</option>
            <option value="fail">fail</option>
          </select>
        </Field>
        <Field label="Document">
          <select value={f.document} onChange={(e) => setFilter({document: e.target.value})} className={input}>
            <option value="">Any</option>
            {docs.map((d) => (
              <option key={d.slug} value={d.slug}>
                {d.country_code} · {d.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="From">
          <input type="date" value={f.date_from} onChange={(e) => setFilter({date_from: e.target.value})} className={input} />
        </Field>
        <Field label="To">
          <input type="date" value={f.date_to} onChange={(e) => setFilter({date_to: e.target.value})} className={input} />
        </Field>
      </div>
      {active && (
        <button type="button" className={`${sbtn.ghost} mb-4`} onClick={() => (setSearch(''), replaceHash('#/orders'))}>
          Clear filters
        </button>
      )}

      {error ? (
        <ErrorNote message={error} />
      ) : !list ? (
        <Loading />
      ) : list.items.length === 0 ? (
        <p className="py-10 text-center text-[15px] text-ink/60">No orders match.</p>
      ) : (
        <Table>
          <thead>
            <tr>
              <th>Order</th>
              <th>Created</th>
              <th>Customer</th>
              <th>Document</th>
              <th>Status</th>
              <th>Verdict</th>
              <th className="text-right">Due</th>
            </tr>
          </thead>
          <tbody>
            {list.items.map((o) => (
              <tr key={o.id} className="hover:bg-white/60">
                <td>
                  <a href={`#/orders/${o.id}`} className={`${link} font-mono text-[13px]`}>
                    {shortId(o.id)}
                  </a>
                </td>
                <td className="whitespace-nowrap text-ink/70">{when(o.created_at)}</td>
                <td className="max-w-[220px] truncate" title={o.customer_email}>
                  {o.customer_email}
                  {o.customer_is_guest && <span className="text-ink/45"> · guest</span>}
                </td>
                <td className="max-w-[240px] truncate text-ink/75" title={o.document_name}>{o.document_name}</td>
                <td>
                  <StatusBadge status={o.status} released={!!o.released_at} />
                  {o.needs_refund && <span className="ml-1 text-[12px] font-semibold text-red-700">refund due</span>}
                </td>
                <td>
                  <VerdictBadge verdict={o.verdict} />
                </td>
                <td className="text-right whitespace-nowrap">{aed(o.amount_due_aed)}</td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}

      {pages > 1 && (
        <nav className="mt-4 flex items-center justify-center gap-3 text-[14px]" aria-label="Pages">
          <a aria-disabled={page === 0} className={`${sbtn.ghost} ${page === 0 ? 'pointer-events-none opacity-40' : ''}`} href={href('orders', {...f, page: String(page - 1)})}>
            ← Newer
          </a>
          <span className="text-ink/60">
            Page {page + 1} of {pages}
          </span>
          <a
            aria-disabled={page + 1 >= pages}
            className={`${sbtn.ghost} ${page + 1 >= pages ? 'pointer-events-none opacity-40' : ''}`}
            href={href('orders', {...f, page: String(page + 1)})}
          >
            Older →
          </a>
        </nav>
      )}
    </>
  );
}
