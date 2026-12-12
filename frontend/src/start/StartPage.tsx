import {useEffect, useState, type FormEvent} from 'react';
import {api, errorText} from '../api/client';
import type {ApiCountry, Declarations, Order} from '../api/types';
import {isRegistered, useMe} from '../api/useMe';
import {countries, pricing} from '../content';
import {FlowHeader, FlowStepLine} from '../flow/FlowHeader';
import {saveOrderId, toBackendSubject} from '../flow/order';
import {readSelection, saveSelection, selectionQuery, type Selection} from '../flow/selection';
import {DEMO} from '../demo/mode';
import {aed, Spinner} from '../ui/kit';
import {COUNTRIES, SUBJECTS, type Country} from './documents';

/** Things the customer tells us up front (the API's declarations). The head covering one keeps
 *  a hijab or turban from being flagged (CLAUDE.md rule 6); the glasses one, for documents
 *  that allow medically needed glasses. */
const DECLARATIONS: {key: keyof Declarations; label: string}[] = [
  {key: 'religious_head_covering', label: 'I wear a head covering for religious reasons'},
  {key: 'medical_head_covering', label: 'I wear a head covering for medical reasons'},
  {key: 'medical_glasses', label: 'I must wear glasses for medical reasons'},
];
const NO_DECLARATIONS: Declarations = {religious_head_covering: false, medical_head_covering: false, medical_glasses: false, wheelchair: false};

/**
 * Step 1 of the customer flow. Same site as the homepage, its own page (start.html).
 * Compact layout: country, document, who it's for and the summary fit in one laptop screen.
 * "Continue" creates the order (POST /api/orders) and carries its id to the camera page.
 */
export function StartPage() {
  // Coming back from the camera page ("← Change document"): start from the previous choice.
  const [prev] = useState(readSelection);
  const [country, setCountry] = useState<string | null>(prev?.country || null);
  const [docSlug, setDocSlug] = useState<string | null>(prev?.doc ?? null);
  const [subject, setSubject] = useState<(typeof SUBJECTS)[number]['id']>(prev?.subject ?? 'adult');

  const [declarations, setDeclarations] = useState<Declarations>(NO_DECLARATIONS);
  const [email, setEmail] = useState('');
  const [me, setMe] = useMe();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const list = useCountries();
  const price = usePrice(docSlug);

  const c = list.find((x) => x.code === country);
  const doc = c?.docs.find((d) => d.slug === docSlug) ?? (c?.docs.length === 1 ? c.docs[0] : undefined);
  // A guest session from an earlier order on this browser already carries an email.
  const needsEmail = me === null && !DEMO;

  // Create the order, then hand the choice + order id to the camera page (URL + sessionStorage).
  async function goToCamera(e?: FormEvent) {
    e?.preventDefault();
    if (!c || !doc || busy) return;
    if (DEMO) {
      // Demo build: no order (no server); the camera page makes the photo in the browser.
      const sel: Selection = {country: c.code, doc: doc.slug, subject};
      saveSelection(sel);
      location.href = `/camera.html?${selectionQuery(sel)}`;
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const order = await api<Order>('/api/orders', {
        method: 'POST',
        body: {country_code: c.code, document_slug: doc.slug, subject: toBackendSubject(subject), declarations, ...(needsEmail ? {email} : {})},
      });
      const sel: Selection = {country: c.code, doc: doc.slug, subject};
      saveSelection(sel);
      saveOrderId(order.id);
      location.href = `/camera.html?${selectionQuery(sel)}&order=${order.id}`;
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }

  // "Not you?": forget the guest session on this browser, then ask for the email again.
  async function switchEmail() {
    await api('/api/auth/logout', {method: 'POST'}).catch(() => undefined);
    setMe(null);
  }

  return (
    <div className="min-h-svh bg-canvas text-ink">
      {/* Header with the flow progress built in (saves a row of height) */}
      <FlowHeader current={0} backHref="/index.html" backLabel="← Back to home" />

      <main className="mx-auto max-w-[1240px] px-5 pt-5 pb-10 md:px-8 md:pt-6">
        {/* Progress on small screens (header has no room there) */}
        <FlowStepLine current={0} className="mb-3" />

        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_330px] lg:items-start">
          <div>
            <h1 className="display text-[clamp(30px,2.8vw,42px)] leading-[1.05]">
              Where is your photo <em className="text-paraiba-deep">for?</em>
            </h1>
            <p className="mt-1.5 text-[14.5px] text-ink/60">We'll apply that country's official size, background and rules automatically.</p>

            {/* 1. Country — one row of six on laptops */}
            <h2 className="mt-5 text-[13px] font-semibold text-ink/55">1. Country</h2>
            <ul className="mt-2 grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-6">
              {list.map((x) => {
                const on = x.code === country;
                return (
                  <li key={x.code}>
                    <button
                      type="button"
                      onClick={() => {
                        setCountry(x.code);
                        setDocSlug(x.docs[0]?.slug ?? null);
                      }}
                      aria-pressed={on}
                      className={`h-full w-full rounded-[16px] border px-3.5 py-3 text-left transition-colors duration-200 ${
                        on ? 'border-paraiba bg-bone ring-2 ring-paraiba/30' : 'border-ink/10 bg-bone/60 hover:border-ink/25'
                      }`}
                    >
                      <span className="text-[11px] font-semibold text-ink/40">{x.code}</span>
                      <span className="display block text-[24px] leading-tight">{x.name}</span>
                      <span className="mt-0.5 block text-[12px] text-ink/55">{countries.find((k) => k.code === x.code)?.docs}</span>
                    </button>
                  </li>
                );
              })}
            </ul>

            {/* 2. Document */}
            <h2 className="mt-5 text-[13px] font-semibold text-ink/55">2. Document</h2>
            {c ? (
              <ul className="mt-2 grid gap-2.5 sm:grid-cols-2">
                {c.docs.map((d) => {
                  const on = doc?.slug === d.slug;
                  return (
                    <li key={d.slug}>
                      <button
                        type="button"
                        onClick={() => {
                          setDocSlug(d.slug);
                        }}
                        aria-pressed={on}
                        className={`flex h-full w-full flex-col rounded-[16px] border px-4 py-3 text-left transition-colors duration-200 ${
                          on ? 'border-paraiba bg-bone ring-2 ring-paraiba/30' : 'border-ink/10 bg-bone/60 hover:border-ink/25'
                        }`}
                      >
                        <span className="flex items-baseline justify-between gap-3">
                          <span className="text-[16px] font-semibold">{d.name}</span>
                          <span className="text-[13px] whitespace-nowrap text-ink/60">{d.size.split(' + ')[0].split(' · ')[0]}</span>
                        </span>
                        <span className="mt-1 line-clamp-1 text-[12.5px] text-ink/50">
                          {d.background} background · {d.note}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="mt-2 rounded-[16px] border border-dashed border-ink/15 px-4 py-4 text-[13.5px] text-ink/45">Pick a country first.</p>
            )}

            {/* 3. Who */}
            <h2 className="mt-5 text-[13px] font-semibold text-ink/55">3. Who is the photo for?</h2>
            <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2">
              <div className="inline-flex flex-wrap gap-1 rounded-full bg-ink/5 p-1">
                {SUBJECTS.map((s) => (
                  <button
                    key={s.id}
                    type="button"
                    onClick={() => setSubject(s.id)}
                    aria-pressed={subject === s.id}
                    className={`rounded-full px-3.5 py-1.5 text-[13.5px] font-medium transition-colors ${
                      subject === s.id ? 'bg-bone text-ink shadow-sm' : 'text-ink/55 hover:text-ink'
                    }`}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
              {subject !== 'adult' && (
                <p className="max-w-[52ch] text-[12.5px] leading-[1.4] text-ink/55">
                  {subject === 'baby'
                    ? 'Eyes may be closed. Lay baby on a plain white sheet — no hands, toys or dummies in the photo.'
                    : 'Some rules are relaxed, but the child must be alone and look at the camera.'}
                </p>
              )}
            </div>

            {/* 4. Declarations */}
            <h2 className="mt-5 text-[13px] font-semibold text-ink/55">4. Anything we should know? <span className="font-normal">(optional)</span></h2>
            <div className="mt-2 flex flex-col gap-1.5 sm:flex-row sm:flex-wrap sm:gap-x-5">
              {DECLARATIONS.map((d) => (
                <label key={d.key} className="flex min-h-10 cursor-pointer items-center gap-2.5 text-[13.5px] text-ink/75">
                  <input
                    type="checkbox"
                    checked={declarations[d.key]}
                    onChange={(e) => setDeclarations((x) => ({...x, [d.key]: e.target.checked}))}
                    className="size-[18px] accent-paraiba-deep"
                  />
                  {d.label}
                </label>
              ))}
            </div>
          </div>

          {/* Summary — capped at screen height so the Continue button never goes off-screen */}
          <aside className="rounded-[22px] bg-ink p-5 text-bone lg:sticky lg:top-[88px] lg:max-h-[calc(100svh-104px)] lg:overflow-y-auto">
            <p className="text-[11.5px] font-semibold tracking-[0.08em] text-paraiba uppercase">Your photo</p>
            {doc && c ? (
              <>
                <p className="display mt-1 text-[24px] leading-tight">{doc.name}</p>
                <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[13.5px]">
                  <dt className="text-bone/50">Size</dt>
                  <dd className="text-right">{doc.size}</dd>
                  <dt className="text-bone/50">Background</dt>
                  <dd className="text-right">{doc.background}</dd>
                  <dt className="text-bone/50">For</dt>
                  <dd className="text-right">{SUBJECTS.find((s) => s.id === subject)!.label}</dd>
                </dl>
                <p className="mt-3 text-[11.5px] font-semibold tracking-[0.08em] text-bone/45 uppercase">Rules we check for you</p>
                <ul className="mt-1.5 space-y-1">
                  {doc.rules.map((r) => (
                    <li key={r} className="flex gap-2 text-[12.5px] leading-[1.35] text-bone/85">
                      <span className="text-paraiba" aria-hidden>
                        ✓
                      </span>
                      {r}
                    </li>
                  ))}
                </ul>
                <div className="mt-3 flex justify-between gap-4 border-t border-bone/10 pt-2.5 text-[13.5px]">
                  <span className="text-bone/50">{DEMO ? 'Demo: a studio portrait on white, made on your device' : pricing.note}</span>
                  <span className="font-semibold">{DEMO ? 'Free' : price ? aed(price) : '…'}</span>
                </div>
                <form onSubmit={goToCamera} className="mt-3">
                  {needsEmail ? (
                    <label className="block text-[12.5px] text-bone/60">
                      Your email — we send the order link and your photo here
                      <input
                        type="email"
                        required
                        autoComplete="email"
                        inputMode="email"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="you@example.com"
                        className="mt-1 h-11 w-full rounded-[12px] border border-bone/15 bg-bone/10 px-3 text-[15px] text-bone placeholder:text-bone/35 focus:border-paraiba focus:outline-none"
                      />
                      <span className="mt-1 block text-[11.5px] text-bone/45">
                        Have an account?{' '}
                        <a href={`/login?next=${encodeURIComponent('/start.html')}`} className="text-paraiba underline-offset-2 hover:underline">
                          Log in
                        </a>{' '}
                        to collect reward points.
                      </span>
                    </label>
                  ) : me && me !== 'loading' ? (
                    <p className="text-[12.5px] text-bone/60">
                      {isRegistered(me) ? 'Logged in as ' : 'Continuing as '}
                      <span className="text-bone">{me.email}</span>
                      {!isRegistered(me) && (
                        <>
                          {' · '}
                          <button type="button" onClick={() => void switchEmail()} className="text-paraiba underline-offset-2 hover:underline">
                            not you?
                          </button>
                        </>
                      )}
                    </p>
                  ) : null}
                  {error && (
                    <p role="alert" className="mt-2 rounded-[12px] bg-amber-100 px-3 py-2 text-[13px] leading-[1.4] text-amber-950">
                      {error}
                    </p>
                  )}
                  <button
                    type="submit"
                    disabled={busy || (me === 'loading' && !DEMO)}
                    className="mt-3 flex h-12 w-full items-center justify-center gap-2 rounded-full bg-paraiba text-[15px] font-semibold text-ink transition-colors hover:bg-pool disabled:opacity-60"
                  >
                    {busy && <Spinner className="size-4 border-ink border-t-transparent" />}
                    {busy ? 'Starting your order…' : 'Continue to camera →'}
                  </button>
                </form>
              </>
            ) : (
              <p className="mt-2 text-[14px] leading-[1.5] text-bone/60">Choose a country to see the official size and the rules we check for your photo.</p>
            )}
          </aside>
        </div>
      </main>
    </div>
  );
}
/**
 * The countries and documents the server offers (GET /api/countries, editable by the admin),
 * with the longer descriptions from documents.ts where we have them. If the server can't be
 * reached, the built-in list is shown; "Continue" then says the server is down.
 */
function useCountries(): Country[] {
  const [list, setList] = useState<Country[]>(COUNTRIES);
  useEffect(() => {
    api<ApiCountry[]>('/api/countries')
      .then((api) => {
        const known = new Map(COUNTRIES.flatMap((c) => c.docs).map((d) => [d.slug, d]));
        setList(
          api
            .map((c) => ({
              code: c.code,
              name: COUNTRIES.find((x) => x.code === c.code)?.name ?? c.name,
              docs: c.documents.map((d) => known.get(d.slug) ?? {slug: d.slug, name: d.name, size: '', background: '', note: '', rules: []}),
            }))
            .filter((c) => c.docs.length > 0),
        );
      })
      .catch(() => undefined);
  }, []);
  return list;
}

/** The current price for a document (GET /api/documents/{slug}); null while unknown. */
function usePrice(slug: string | null): string | null {
  const [price, setPrice] = useState<{slug: string; aed: string} | null>(null);
  useEffect(() => {
    if (!slug) return;
    let alive = true;
    api<{price_aed: string}>(`/api/documents/${encodeURIComponent(slug)}`)
      .then((d) => alive && setPrice({slug, aed: d.price_aed}))
      .catch(() => alive && setPrice({slug, aed: String(pricing.price)})); // offline: the advertised price
    return () => {
      alive = false;
    };
  }, [slug]);
  return price?.slug === slug ? price.aed : null;
}
