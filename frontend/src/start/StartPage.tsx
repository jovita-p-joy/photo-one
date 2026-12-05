import {useState} from 'react';
import {countries, formatPrice, pricing} from '../content';
import {FlowHeader, FlowStepLine} from '../flow/FlowHeader';
import {readSelection, saveSelection, selectionQuery, type Selection} from '../flow/selection';
import {COUNTRIES, SUBJECTS} from './documents';

/**
 * Step 1 of the customer flow. Same site as the homepage, its own page
 * (start.html here; /start in the Next.js app).
 * Compact layout: country, document, who it's for and the summary all fit in
 * one laptop screen (incl. 125% Windows scaling) without scrolling.
 */
export function StartPage() {
  // Coming back from the camera page ("← Change document"): start from the previous choice.
  const [prev] = useState(readSelection);
  const [country, setCountry] = useState<string | null>(prev?.country || null);
  const [docSlug, setDocSlug] = useState<string | null>(prev?.doc ?? null);
  const [subject, setSubject] = useState<(typeof SUBJECTS)[number]['id']>(prev?.subject ?? 'adult');

  const c = COUNTRIES.find((x) => x.code === country);
  const doc = c?.docs.find((d) => d.slug === docSlug) ?? (c?.docs.length === 1 ? c.docs[0] : undefined);

  // Step 2: hand the choice to the camera page (URL + sessionStorage, see flow/selection.ts).
  function goToCamera() {
    if (!c || !doc) return;
    const sel: Selection = {country: c.code, doc: doc.slug, subject};
    saveSelection(sel);
    location.href = `./camera.html?${selectionQuery(sel)}`;
  }

  return (
    <div className="min-h-svh bg-canvas text-ink">
      {/* Header with the flow progress built in (saves a row of height) */}
      <FlowHeader current={0} backHref="./index.html" backLabel="← Back to home" />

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
              {COUNTRIES.map((x) => {
                const on = x.code === country;
                return (
                  <li key={x.code}>
                    <button
                      type="button"
                      onClick={() => {
                        setCountry(x.code);
                        setDocSlug(x.docs[0].slug);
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
                  <span className="text-bone/50">{pricing.note}</span>
                  <span className="font-semibold">{formatPrice(pricing.price)}</span>
                </div>
                <button
                  type="button"
                  onClick={goToCamera}
                  className="mt-3 h-12 w-full rounded-full bg-paraiba text-[15px] font-semibold text-ink transition-colors hover:bg-pool"
                >
                  Continue to camera →
                </button>
                <p className="mt-2 text-[11.5px] text-bone/40">Price is a placeholder until Photo One confirms it.</p>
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