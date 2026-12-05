/** Audit log: who did what and when, newest first; each row opens its before/after. */
import {Fragment, useEffect, useState} from 'react';
import {errorText} from '../api/client';
import {ErrorNote, Loading} from '../ui/kit';
import {adminApi, qs} from './api';
import {href, replaceHash} from './hash';
import type {AuditEntry} from './types';
import {Field, H1, input, JsonDiff, link, sbtn, Table, when} from './ui';

const PAGE = 100;

const TARGET_LINK: Record<string, (id: string) => string> = {
  order: (id) => `#/orders/${id}`,
  document: (id) => `#/rules/${id}`,
  setting: () => '#/settings',
};

export function AuditPage({params}: {params: URLSearchParams}) {
  const targetType = params.get('target_type') ?? '';
  const targetId = params.get('target_id') ?? '';
  const [rows, setRows] = useState<AuditEntry[] | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<number | null>(null);

  async function load(offset: number) {
    setError(null);
    try {
      const page = await adminApi<AuditEntry[]>(`/api/admin/audit${qs({target_type: targetType, target_id: targetId, limit: PAGE, offset})}`);
      setRows((rs) => (offset ? [...(rs ?? []), ...page] : page));
      setMore(page.length === PAGE); // a full page: there may be more
    } catch (e) {
      setError(errorText(e));
    }
  }
  useEffect(() => {
    setRows(null);
    void load(0);
    // reload when the filter in the URL changes
  }, [targetType, targetId]);

  return (
    <>
      <H1>Audit log</H1>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <Field label="What">
          <select value={targetType} onChange={(e) => replaceHash(href('audit', {target_type: e.target.value}))} className={`${input} w-[180px]`}>
            <option value="">Everything</option>
            <option value="order">Orders</option>
            <option value="payment">Payments</option>
            <option value="document">Rules</option>
            <option value="setting">Settings</option>
          </select>
        </Field>
        {targetId && (
          <button type="button" className={sbtn.ghost} onClick={() => replaceHash(href('audit', {target_type: targetType}))}>
            Only {targetId.slice(0, 12)}… ✕
          </button>
        )}
      </div>

      {error ? (
        <ErrorNote message={error} onRetry={() => void load(0)} />
      ) : !rows ? (
        <Loading />
      ) : rows.length === 0 ? (
        <p className="py-10 text-center text-[15px] text-ink/60">Nothing logged yet.</p>
      ) : (
        <Table>
          <thead>
            <tr>
              <th>When</th>
              <th>Who</th>
              <th>Action</th>
              <th>Target</th>
              <th>Note</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((a) => {
              const to = TARGET_LINK[a.target_type]?.(a.target_id);
              return (
                <Fragment key={a.id}>
                  <tr className="hover:bg-white/60">
                    <td className="whitespace-nowrap text-ink/70">{when(a.created_at)}</td>
                    <td>{a.admin_email}</td>
                    <td className="font-mono text-[12.5px]">{a.action}</td>
                    <td className="font-mono text-[12.5px]">
                      {to ? (
                        <a href={to} className={link}>
                          {a.target_type} {a.target_id.slice(0, 18)}
                        </a>
                      ) : (
                        `${a.target_type} ${a.target_id.slice(0, 18)}`
                      )}
                    </td>
                    <td className="max-w-[280px] truncate text-ink/75" title={a.note ?? ''}>
                      {a.note || '—'}
                    </td>
                    <td className="text-right">
                      <button type="button" aria-expanded={open === a.id} className="text-[13px] font-semibold text-paraiba-deep hover:underline" onClick={() => setOpen(open === a.id ? null : a.id)}>
                        {open === a.id ? 'Hide' : 'Before / after'}
                      </button>
                    </td>
                  </tr>
                  {open === a.id && (
                    <tr>
                      <td colSpan={6} className="bg-white/50">
                        <JsonDiff before={a.before} after={a.after} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </Table>
      )}
      {more && (
        <div className="mt-4 text-center">
          <button type="button" className={sbtn.ghost} onClick={() => void load(rows?.length ?? 0)}>
            Load more
          </button>
        </div>
      )}
    </>
  );
}
