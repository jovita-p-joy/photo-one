/**
 * Rules: the documents list, and one document's editor.
 * The editor works on a copy of the rule JSON. The form changes only the main fields
 * (size, head %, background, edits_allowed); the Raw JSON tab shows and edits all of it.
 * Saving sends the whole rule; the API validates it against the engine's schema and lists
 * every problem (422), which we show by field path. Each save is a new version; any older
 * version can be compared with the current one and restored (as a new version again).
 */
import {useCallback, useEffect, useState, type ReactNode} from 'react';
import {errorText} from '../api/client';
import {aed, ErrorNote, Loading, Panel} from '../ui/kit';
import {adminApi, fieldErrors} from './api';
import type {DocumentRow, DocumentView, Rule} from './types';
import {Badge, Busy, Confirm, Errors, Field, H1, H2, input, JsonDiff, link, sbtn, Table, textarea, when} from './ui';

// ------------------------------------------------------------------ list

export function RulesPage() {
  const [docs, setDocs] = useState<DocumentRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    setError(null);
    adminApi<DocumentRow[]>('/api/admin/documents')
      .then(setDocs)
      .catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!docs) return <Loading />;
  return (
    <>
      <H1>Document rules</H1>
      <Table>
        <thead>
          <tr>
            <th>Document</th>
            <th>Country</th>
            <th>Type</th>
            <th>Version</th>
            <th>Price</th>
            <th>State</th>
          </tr>
        </thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.slug} className="hover:bg-white/60">
              <td>
                <a href={`#/rules/${d.slug}`} className={link}>
                  {d.name}
                </a>
                <div className="font-mono text-[11.5px] text-ink/45">{d.slug}</div>
              </td>
              <td>{d.country_code}</td>
              <td className="text-ink/70">{d.doc_type.replace('_', ' ')}</td>
              <td>v{d.current_version}</td>
              <td className="whitespace-nowrap">{aed(d.price_aed)}</td>
              <td className="space-x-1">
                {d.needs_confirmation && <Badge tone="warn">to confirm</Badge>}
                {d.edited_by_admin && <Badge tone="wait">edited {when(d.updated_at)}</Badge>}
                {!d.is_active && <Badge tone="dim">inactive</Badge>}
              </td>
            </tr>
          ))}
        </tbody>
      </Table>
    </>
  );
}

// ------------------------------------------------------------------ editor

type Obj = Record<string, unknown>;

/** A copy of `obj` with the value at `path` replaced (the form never mutates the draft). */
function setIn(obj: unknown, path: (string | number)[], value: unknown): unknown {
  if (!path.length) return value;
  const [k, ...rest] = path;
  const base: Obj | unknown[] = Array.isArray(obj) ? [...obj] : {...((obj as Obj) ?? {})};
  (base as Obj)[k as string] = setIn((obj as Obj | undefined)?.[k as string], rest, value);
  return base;
}

function getIn(obj: unknown, path: (string | number)[]): unknown {
  return path.reduce<unknown>((o, k) => (o as Obj | undefined)?.[k as string], obj);
}

/** "" -> null (the API then names the missing field), anything else -> a number. */
const num = (s: string) => (s.trim() === '' ? null : Number(s));

export function RuleEditor({slug}: {slug: string}) {
  const [view, setView] = useState<DocumentView | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [draft, setDraft] = useState<Rule | null>(null);
  const [tab, setTab] = useState<'form' | 'json'>('form');
  const [jsonText, setJsonText] = useState('');
  const [jsonError, setJsonError] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<string[] | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const [restoring, setRestoring] = useState(false);

  const load = useCallback(() => {
    setLoadError(null);
    adminApi<DocumentView>(`/api/admin/documents/${slug}`)
      .then((v) => {
        setView(v);
        setDraft(v.rule);
        setJsonText(JSON.stringify(v.rule, null, 2));
        setJsonError(null);
      })
      .catch((e) => setLoadError(errorText(e)));
  }, [slug]);
  useEffect(load, [load]);

  if (loadError) return <ErrorNote message={loadError} onRetry={load} />;
  if (!view || !draft) return <Loading />;

  const dirty = JSON.stringify(draft) !== JSON.stringify(view.rule);
  const set = (path: (string | number)[], value: unknown) => {
    const next = setIn(draft, path, value) as Rule;
    setDraft(next);
    setJsonText(JSON.stringify(next, null, 2));
  };

  function onJson(text: string) {
    setJsonText(text);
    try {
      setDraft(JSON.parse(text));
      setJsonError(null);
    } catch (e) {
      setJsonError(`Not valid JSON: ${(e as Error).message}`); // the draft keeps the last valid JSON
    }
  }

  async function save() {
    setBusy(true);
    setErrors(null);
    setFlash(null);
    try {
      const r = await adminApi<{current_version: number; changed: string[]}>(`/api/admin/documents/${slug}`, {
        method: 'PUT',
        body: {rule: draft, change_note: note.trim()},
      });
      setFlash(`Saved as version ${r.current_version} (changed: ${r.changed.join(', ')}).`);
      setNote('');
      load();
    } catch (e) {
      setErrors(fieldErrors(e));
    } finally {
      setBusy(false);
    }
  }

  async function restore(version: number) {
    setBusy(true);
    setErrors(null);
    try {
      const r = await adminApi<{current_version: number}>(`/api/admin/documents/${slug}/restore`, {method: 'POST', body: {version}});
      setFlash(`Version ${version} restored as version ${r.current_version}.`);
      setPicked(null);
      load();
    } catch (e) {
      setErrors(fieldErrors(e));
    } finally {
      setBusy(false);
      setRestoring(false);
    }
  }

  const editsAllowed = !!draft.edits_allowed;
  const outputs = (Array.isArray(draft.outputs) ? draft.outputs : []) as Obj[];
  const pair = (path: string[], label: string, nullable = false) => {
    const v = getIn(draft, path) as [number | null, number | null] | null;
    return (
      <div className="grid grid-cols-2 gap-2">
        {[0, 1].map((i) => (
          <Field key={i} label={`${label} ${i ? 'max' : 'min'}`}>
            <input
              type="number"
              step="0.1"
              value={v?.[i] ?? ''}
              placeholder={nullable ? 'not checked' : ''}
              onChange={(e) => {
                const next: (number | null)[] = [v?.[0] ?? null, v?.[1] ?? null];
                next[i] = num(e.target.value);
                set(path, nullable && next.every((x) => x === null) ? null : next);
              }}
              className={input}
            />
          </Field>
        ))}
      </div>
    );
  };
  const numField = (path: (string | number)[], label: string) => (
    <Field label={label}>
      <input
        type="number"
        value={(getIn(draft, path) as number | null | undefined) ?? ''}
        onChange={(e) => set(path, num(e.target.value))}
        className={input}
      />
    </Field>
  );
  const pickedVersion = view.versions.find((v) => v.version === picked);

  return (
    <>
      <a href="#/rules" className="text-[13.5px] font-semibold text-ink/60 hover:text-ink">
        ← Rules
      </a>
      <H1 aside={<span className="text-[14px] text-ink/55">current: version {view.current_version}</span>}>
        {view.name} <span className="font-mono text-[15px] text-ink/45">{slug}</span>
      </H1>
      {flash && (
        <p role="status" className="mb-4 rounded-[14px] bg-pool/60 px-4 py-2.5 text-[14px] font-medium text-paraiba-deep">
          {flash}
        </p>
      )}

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_380px] lg:items-start">
        <Panel className="min-w-0 p-5">
          <div role="tablist" className="mb-4 inline-flex rounded-full bg-ink/6 p-1">
            {(['form', 'json'] as const).map((t) => (
              <button
                key={t}
                role="tab"
                aria-selected={tab === t}
                type="button"
                onClick={() => setTab(t)}
                className={`min-h-9 rounded-full px-4 text-[13.5px] font-semibold ${tab === t ? 'bg-bone text-ink shadow' : 'text-ink/60'}`}
              >
                {t === 'form' ? 'Main fields' : 'Raw JSON'}
              </button>
            ))}
          </div>

          {tab === 'json' ? (
            <>
              <textarea
                aria-label="Rule JSON"
                spellCheck={false}
                value={jsonText}
                onChange={(e) => onJson(e.target.value)}
                rows={28}
                className={`${textarea} font-mono text-[12.5px] leading-[1.5]`}
              />
              {jsonError && <p className="mt-2 text-[13px] font-medium text-red-700">{jsonError}</p>}
            </>
          ) : (
            <div className="space-y-5">
              <Group title="Document">
                <Field label="Name" className="sm:col-span-2">
                  <input value={String(draft.name ?? '')} onChange={(e) => set(['name'], e.target.value)} className={input} />
                </Field>
                <label className="flex items-center gap-2 text-[14px] sm:col-span-2">
                  <input
                    type="checkbox"
                    checked={editsAllowed}
                    onChange={(e) => {
                      // The schema allows a background colour only when edits are allowed.
                      let next = setIn(draft, ['edits_allowed'], e.target.checked);
                      next = setIn(next, ['background', 'target'], e.target.checked ? (getIn(view.rule, ['background', 'target']) ?? '#FFFFFF') : null);
                      setDraft(next as Rule);
                      setJsonText(JSON.stringify(next, null, 2));
                    }}
                    className="size-4 accent-paraiba-deep"
                  />
                  <span>
                    <b>edits_allowed</b>: background replacement and mild fixes. Off = crop/resize only, the real background is checked.
                  </span>
                </label>
              </Group>

              <Group title="Background">
                <Field label="Target colour (used when replacing)">
                  <div className="mt-1 flex gap-2">
                    <input
                      type="color"
                      disabled={!editsAllowed}
                      value={String(getIn(draft, ['background', 'target']) ?? '#ffffff')}
                      onChange={(e) => set(['background', 'target'], e.target.value.toUpperCase())}
                      className="h-10 w-12 cursor-pointer rounded-[10px] border border-ink/15 bg-bone disabled:opacity-40"
                      aria-label="Pick the colour"
                    />
                    <input
                      disabled={!editsAllowed}
                      value={String(getIn(draft, ['background', 'target']) ?? '')}
                      placeholder={editsAllowed ? '#FFFFFF' : 'none: never replaced'}
                      onChange={(e) => set(['background', 'target'], e.target.value || null)}
                      className={`${input} mt-0 font-mono disabled:opacity-60`}
                    />
                  </div>
                </Field>
                <Field label="Accepted colour families (comma-separated)">
                  <input
                    value={((getIn(draft, ['background', 'accepted']) as string[] | undefined) ?? []).join(', ')}
                    onChange={(e) =>
                      set(
                        ['background', 'accepted'],
                        e.target.value.split(',').map((s) => s.trim()).filter(Boolean),
                      )
                    }
                    className={input}
                  />
                </Field>
              </Group>

              <Group title="Head">
                {pair(['head', 'height_pct'], 'Head height %')}
                {pair(['head', 'eye_line_pct'], 'Eye line % from bottom', true)}
              </Group>

              {outputs.map((o, i) => (
                <Group key={i} title={`Output “${String(o.id)}” · ${String(o.kind)}`}>
                  {o.kind === 'print' ? (
                    <div className="grid grid-cols-3 gap-2 sm:col-span-2">
                      {numField(['outputs', i, 'width_mm'], 'Width mm')}
                      {numField(['outputs', i, 'height_mm'], 'Height mm')}
                      {numField(['outputs', i, 'dpi'], 'DPI')}
                    </div>
                  ) : (
                    <div className="grid grid-cols-2 gap-2 sm:col-span-2 md:grid-cols-4">
                      {o.min_width_px != null ? numField(['outputs', i, 'min_width_px'], 'Min width px') : numField(['outputs', i, 'width_px'], 'Width px')}
                      {o.min_height_px != null ? numField(['outputs', i, 'min_height_px'], 'Min height px') : numField(['outputs', i, 'height_px'], 'Height px')}
                      {numField(['outputs', i, 'min_kb'], 'Min KB')}
                      {numField(['outputs', i, 'max_kb'], 'Max KB')}
                    </div>
                  )}
                </Group>
              ))}
              <p className="text-[12.5px] text-ink/55">Everything else (tips, sources, children, quality overrides…) is in the Raw JSON tab.</p>
            </div>
          )}

          <div className="mt-5 space-y-3 border-t border-ink/8 pt-4">
            {dirty && (
              <details className="rounded-[12px] bg-ink/4 p-3">
                <summary className="cursor-pointer text-[13px] font-semibold">Your changes</summary>
                <div className="mt-2">
                  <JsonDiff before={view.rule} after={draft} />
                </div>
              </details>
            )}
            <Field label="What changed and why (3–500 characters, kept with the version)">
              <input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} className={input} placeholder="e.g. head height per the 2026 consulate page" />
            </Field>
            <Errors lines={errors} />
            <div className="flex flex-wrap gap-2">
              <button type="button" className={sbtn.dark} disabled={busy || !dirty || !!jsonError || note.trim().length < 3} onClick={save}>
                <Busy busy={busy}>Save as version {view.current_version + 1}</Busy>
              </button>
              <button
                type="button"
                className={sbtn.ghost}
                disabled={!dirty}
                onClick={() => {
                  setDraft(view.rule);
                  setJsonText(JSON.stringify(view.rule, null, 2));
                  setJsonError(null);
                  setErrors(null);
                }}
              >
                Discard changes
              </button>
            </div>
          </div>
        </Panel>

        <Panel className="p-5 lg:sticky lg:top-32">
          <H2>Version history</H2>
          <ol className="max-h-[38vh] space-y-1 overflow-y-auto pr-1">
            {view.versions.map((v) => (
              <li key={v.version}>
                <button
                  type="button"
                  onClick={() => setPicked(v.version === picked ? null : v.version)}
                  className={`w-full rounded-[12px] px-3 py-2 text-left text-[13px] ${picked === v.version ? 'bg-ink text-bone' : 'hover:bg-ink/5'}`}
                >
                  <span className="font-semibold">v{v.version}</span>
                  {v.version === view.current_version && <span className="ml-2 text-[11.5px] opacity-70">current</span>}
                  <span className="float-right opacity-60">{when(v.created_at)}</span>
                  <div className="truncate opacity-75">{v.change_note || (v.changed_by ? '—' : 'from the rule file')}</div>
                </button>
              </li>
            ))}
          </ol>
          {pickedVersion && pickedVersion.version !== view.current_version && (
            <div className="mt-4 border-t border-ink/8 pt-3">
              <p className="mb-2 text-[13px] text-ink/70">
                Restoring v{pickedVersion.version} would change (current → v{pickedVersion.version}):
              </p>
              <div className="max-h-[30vh] overflow-y-auto">
                <JsonDiff before={view.rule} after={pickedVersion.rule} />
              </div>
              <button type="button" className={`${sbtn.ghost} mt-3`} onClick={() => setRestoring(true)}>
                Restore v{pickedVersion.version}…
              </button>
            </div>
          )}
        </Panel>
      </div>

      <Confirm
        open={restoring && !!pickedVersion}
        title={`Restore version ${picked}?`}
        confirmLabel="Restore"
        busy={busy}
        onCancel={() => setRestoring(false)}
        onConfirm={() => picked && void restore(picked)}
      >
        <p>
          It is saved as a new version ({view.current_version + 1}); the history stays. New orders use it at once; orders already made keep their own version.
          {dirty && ' Your unsaved changes in the editor are dropped.'}
        </p>
      </Confirm>
    </>
  );
}

function Group({title, children}: {title: string; children: ReactNode}) {
  return (
    <fieldset className="grid gap-3 sm:grid-cols-2">
      <legend className="mb-2 text-[12.5px] font-semibold tracking-wide text-ink/55 uppercase">{title}</legend>
      {children}
    </fieldset>
  );
}
