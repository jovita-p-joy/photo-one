/**
 * Settings: prices, reward points, review policy, link lifetime. Each block saves its own
 * setting key (PUT /api/admin/settings/{key}) and shows that key's validation errors.
 */
import {useCallback, useEffect, useState, type ReactNode} from 'react';
import {errorText} from '../api/client';
import {aed, ErrorNote, Loading, Panel} from '../ui/kit';
import {adminApi, fieldErrors} from './api';
import type {DocumentRow, SettingsValues, SettingsView} from './types';
import {Busy, Errors, Field, H1, H2, input, sbtn} from './ui';

export function SettingsPage() {
  const [view, setView] = useState<SettingsView | null>(null);
  const [docs, setDocs] = useState<DocumentRow[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    Promise.all([adminApi<SettingsView>('/api/admin/settings'), adminApi<DocumentRow[]>('/api/admin/documents')])
      .then(([s, d]) => {
        setView(s);
        setDocs(d);
      })
      .catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!view) return <Loading />;
  const v = view.values;

  return (
    <>
      <H1>Settings</H1>
      <div className="grid gap-5 lg:grid-cols-2 lg:items-start">
        <Prices value={v.prices} docs={docs} effective={view.effective_prices} onSaved={load} />
        <div className="space-y-5">
          <Rewards value={v.reward_rules} onSaved={load} />
          <Policy values={v} onSaved={load} />
        </div>
      </div>
    </>
  );
}

/** One settings block: its fields, a Save button, its errors, a "saved" note. */
function useSave(key: string, onSaved: () => void) {
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<string[] | null>(null);
  const [saved, setSaved] = useState(false);
  async function save(value: unknown) {
    setBusy(true);
    setErrors(null);
    setSaved(false);
    try {
      await adminApi(`/api/admin/settings/${key}`, {method: 'PUT', body: {value}});
      setSaved(true);
      onSaved();
    } catch (e) {
      setErrors(fieldErrors(e));
    } finally {
      setBusy(false);
    }
  }
  return {busy, errors, saved, save};
}

function Block({title, children, s, onSave, dirty}: {title: string; children: ReactNode; s: ReturnType<typeof useSave>; onSave: () => void; dirty: boolean}) {
  return (
    <Panel className="p-5">
      <H2>{title}</H2>
      <div className="space-y-3">{children}</div>
      <div className="mt-4 flex items-center gap-3">
        <button type="button" className={sbtn.dark} disabled={s.busy || !dirty} onClick={onSave}>
          <Busy busy={s.busy}>Save</Busy>
        </button>
        {s.saved && !dirty && <span className="text-[13px] font-medium text-paraiba-deep">Saved.</span>}
      </div>
      <div className="mt-3">
        <Errors lines={s.errors} />
      </div>
    </Panel>
  );
}

function Prices({value, docs, effective, onSaved}: {value: SettingsValues['prices']; docs: DocumentRow[]; effective: Record<string, string>; onSaved: () => void}) {
  const [def, setDef] = useState(value.default);
  const [by, setBy] = useState<Record<string, string>>(value.by_document);
  const s = useSave('prices', onSaved);
  // blank per-document price = use the default (the key is left out)
  const next = {default: def.trim(), by_document: Object.fromEntries(Object.entries(by).filter(([, p]) => p.trim() !== '').map(([k, p]) => [k, p.trim()]))};
  const dirty = JSON.stringify(next) !== JSON.stringify(value);
  return (
    <Block title="Price per document (AED)" s={s} dirty={dirty} onSave={() => void s.save(next)}>
      <Field label="Default price, for every document without its own">
        <input inputMode="decimal" value={def} onChange={(e) => setDef(e.target.value)} className={`${input} block max-w-[180px]`} />
      </Field>
      <table className="w-full text-[13.5px]">
        <thead>
          <tr className="text-left text-[11.5px] tracking-wide text-ink/50 uppercase">
            <th className="py-1 font-semibold">Document</th>
            <th className="py-1 font-semibold">Own price</th>
            <th className="py-1 text-right font-semibold">Charged now</th>
          </tr>
        </thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.slug} className="border-t border-ink/8">
              <td className="py-1.5 pr-2">
                {d.country_code} · {d.name}
              </td>
              <td className="py-1.5 pr-2">
                <input
                  aria-label={`Price for ${d.name}`}
                  inputMode="decimal"
                  placeholder="default"
                  value={by[d.slug] ?? ''}
                  onChange={(e) => setBy({...by, [d.slug]: e.target.value})}
                  className={`${input} mt-0 h-9 w-[120px]`}
                />
              </td>
              <td className="py-1.5 text-right whitespace-nowrap text-ink/70">{effective[d.slug] ? aed(effective[d.slug]) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Block>
  );
}

function Rewards({value, onSaved}: {value: SettingsValues['reward_rules']; onSaved: () => void}) {
  const [earn, setEarn] = useState(String(value.earn_per_aed));
  const [worth, setWorth] = useState(String(value.point_value_aed));
  const [pct, setPct] = useState(String(value.max_redeem_pct));
  const s = useSave('reward_rules', onSaved);
  const next = {earn_per_aed: earn.trim(), point_value_aed: worth.trim(), max_redeem_pct: Number(pct)};
  const dirty = next.earn_per_aed !== String(value.earn_per_aed) || next.point_value_aed !== String(value.point_value_aed) || next.max_redeem_pct !== value.max_redeem_pct;
  return (
    <Block title="Reward points" s={s} dirty={dirty} onSave={() => void s.save(next)}>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Points earned per AED paid">
          <input inputMode="decimal" value={earn} onChange={(e) => setEarn(e.target.value)} className={input} />
        </Field>
        <Field label="AED value of one point">
          <input inputMode="decimal" value={worth} onChange={(e) => setWorth(e.target.value)} className={input} />
        </Field>
        <Field label="Max % of a price paid with points">
          <input type="number" min={0} max={90} value={pct} onChange={(e) => setPct(e.target.value)} className={input} />
        </Field>
      </div>
    </Block>
  );
}

function Policy({values, onSaved}: {values: SettingsValues; onSaved: () => void}) {
  const [review, setReview] = useState(values.review_warn_before_release);
  const [days, setDays] = useState(String(values.download_link_days));
  const sReview = useSave('review_warn_before_release', onSaved);
  const sDays = useSave('download_link_days', onSaved);
  return (
    <>
      <Block title="Review before release" s={sReview} dirty={review !== values.review_warn_before_release} onSave={() => void sReview.save(review)}>
        <label className="flex items-start gap-2 text-[14px]">
          <input type="checkbox" checked={review} onChange={(e) => setReview(e.target.checked)} className="mt-1 size-4 accent-paraiba-deep" data-testid="review-before-release" />
          <span>
            Hold paid photos with a <b>WARN</b> verdict until an admin approves them. Off = WARN photos are released as soon as they are paid.
          </span>
        </label>
      </Block>
      <Block title="Download links" s={sDays} dirty={Number(days) !== values.download_link_days} onSave={() => void sDays.save(Number(days))}>
        <Field label="Days a customer can download after release (1–30)">
          <input type="number" min={1} max={30} value={days} onChange={(e) => setDays(e.target.value)} className={`${input} block max-w-[120px]`} />
        </Field>
      </Block>
    </>
  );
}
