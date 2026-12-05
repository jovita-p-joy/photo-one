/** Dashboard: today's numbers, each a link to the list behind it. */
import {useEffect, useState} from 'react';
import {errorText} from '../api/client';
import {aed, ErrorNote, Loading, Panel} from '../ui/kit';
import {adminApi, qs, tzOffset} from './api';
import {href} from './hash';
import type {Stats} from './types';
import {H1} from './ui';

export function Dashboard() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState<string | null>(null);

  function load() {
    setError(null);
    adminApi<Stats>(`/api/admin/stats${qs({tz_offset_min: tzOffset()})}`)
      .then(setStats)
      .catch((e) => setError(errorText(e)));
  }
  useEffect(load, []);

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!stats) return <Loading />;

  const day = stats.day;
  const cards = [
    {label: 'Orders today', value: String(stats.orders_today), to: href('orders', {date_from: day, date_to: day}), note: 'Created since midnight, your time'},
    {label: 'Waiting for review', value: String(stats.waiting_review), to: '#/review', note: 'Paid WARN photos and refunds to make', urgent: stats.waiting_review > 0},
    {label: 'Failed photos', value: String(stats.failed_photos), to: href('orders', {status: 'reupload_requested', verdict: 'fail'}), note: 'Waiting for the customer’s retake'},
    {label: 'Paid today', value: aed(stats.paid_today_aed), to: href('orders', {status: 'paid'}), note: `All time ${aed(stats.paid_total_aed)} · mock payments`},
  ];

  return (
    <>
      <H1 aside={<span className="text-[14px] text-ink/55">{new Date(day + 'T00:00').toLocaleDateString('en-GB', {weekday: 'long', day: 'numeric', month: 'long'})}</span>}>
        Dashboard
      </H1>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {cards.map((c) => (
          <a key={c.label} href={c.to} className="group" data-testid={`stat-${c.label.toLowerCase().replace(/\s+/g, '-')}`}>
            <Panel className={`h-full p-5 transition-colors group-hover:border-paraiba/60 ${c.urgent ? 'ring-2 ring-amber-300' : ''}`}>
              <p className="label text-ink/55">{c.label}</p>
              <p className="display mt-2 text-[44px] leading-none">{c.value}</p>
              <p className="mt-3 text-[13px] text-ink/55">{c.note}</p>
              <p className="mt-3 text-[13.5px] font-semibold text-paraiba-deep">Open →</p>
            </Panel>
          </a>
        ))}
      </div>
    </>
  );
}
