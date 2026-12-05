/** Account pages: login, register, verify-email (the link in the welcome email) and "My account". */
import {useEffect, useRef, useState, type FormEvent, type ReactNode} from 'react';
import {api, ApiError, errorText} from '../api/client';
import type {Order, Points, User} from '../api/types';
import {isRegistered, useMe} from '../api/useMe';
import {orderUrl} from '../flow/links';
import {aed, btn, ErrorNote, Loading, Panel, SitePage, Spinner} from '../ui/kit';

/** ?next= only to our own pages (never to another site: an "open redirect"). */
function nextUrl(fallback = '/account'): string {
  const n = new URLSearchParams(location.search).get('next');
  return n && n.startsWith('/') && !n.startsWith('//') ? n : fallback;
}

function Field({label, children}: {label: string; children: ReactNode}) {
  return (
    <label className="block text-[13.5px] font-medium text-ink/70">
      {label}
      {children}
    </label>
  );
}
const input = 'mt-1 h-12 w-full rounded-[12px] border border-ink/15 bg-bone px-3.5 text-[16px] text-ink focus:border-paraiba-deep focus:outline-none';

function SubmitButton({busy, children}: {busy: boolean; children: ReactNode}) {
  return (
    <button type="submit" disabled={busy} className={`${btn.dark} mt-2 w-full gap-2`}>
      {busy && <Spinner className="size-4" />}
      {children}
    </button>
  );
}

// ------------------------------------------------------------------ login

export function LoginPage() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api<User>('/api/auth/login', {method: 'POST', body: {email, password}});
      location.href = nextUrl();
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }

  return (
    <SitePage narrow>
      <h1 className="display text-[40px] leading-[1.02]">Log in</h1>
      <p className="mt-1.5 text-[14.5px] text-ink/60">See your orders and use your reward points.</p>
      <Panel className="mt-5 p-5">
        <form onSubmit={submit} className="flex flex-col gap-3">
          <Field label="Email">
            <input className={input} type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </Field>
          <Field label="Password">
            <input className={input} type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </Field>
          {error && <ErrorNote message={error} />}
          <SubmitButton busy={busy}>Log in</SubmitButton>
        </form>
      </Panel>
      <p className="mt-4 text-center text-[14px] text-ink/60">
        New here?{' '}
        <a href={`/register?next=${encodeURIComponent(nextUrl())}`} className="font-semibold text-paraiba-deep underline-offset-2 hover:underline">
          Create an account
        </a>
      </p>
    </SitePage>
  );
}

// ------------------------------------------------------------------ register

export function RegisterPage() {
  const [form, setForm] = useState({name: '', email: '', mobile: '', password: ''});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm((f) => ({...f, [k]: e.target.value}));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api<User>('/api/auth/register', {method: 'POST', body: form});
      location.href = nextUrl();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 409 ? 'An account with this email already exists. Log in instead.' : errorText(err));
      setBusy(false);
    }
  }

  return (
    <SitePage narrow>
      <h1 className="display text-[40px] leading-[1.02]">Create an account</h1>
      <p className="mt-1.5 text-[14.5px] text-ink/60">Keep your orders in one place and earn reward points on every photo.</p>
      <Panel className="mt-5 p-5">
        <form onSubmit={submit} className="flex flex-col gap-3">
          <Field label="Full name">
            <input className={input} required autoComplete="name" value={form.name} onChange={set('name')} />
          </Field>
          <Field label="Email">
            <input className={input} type="email" required autoComplete="email" value={form.email} onChange={set('email')} />
          </Field>
          <Field label="Mobile number">
            <input className={input} type="tel" required autoComplete="tel" inputMode="tel" placeholder="+971 50 123 4567" value={form.mobile} onChange={set('mobile')} />
          </Field>
          <Field label="Password (at least 8 characters)">
            <input className={input} type="password" required minLength={8} autoComplete="new-password" value={form.password} onChange={set('password')} />
          </Field>
          {error && <ErrorNote message={error} />}
          <SubmitButton busy={busy}>Create account</SubmitButton>
        </form>
      </Panel>
      <p className="mt-4 text-center text-[14px] text-ink/60">
        Already have one?{' '}
        <a href={`/login?next=${encodeURIComponent(nextUrl())}`} className="font-semibold text-paraiba-deep underline-offset-2 hover:underline">
          Log in
        </a>
      </p>
    </SitePage>
  );
}

// ------------------------------------------------------------------ verify email

type VerifyState = {kind: 'working'} | {kind: 'done'; linked: number} | {kind: 'bad'} | {kind: 'error'; message: string};

export function VerifyEmailPage() {
  const token = new URLSearchParams(location.search).get('token');
  const [state, setState] = useState<VerifyState>(token ? {kind: 'working'} : {kind: 'bad'});
  const [me] = useMe();
  const [resent, setResent] = useState<string | null>(null);
  const sent = useRef(false);

  function verify() {
    if (!token) return;
    setState({kind: 'working'});
    api<{email_verified: boolean; linked_orders: number}>('/api/auth/verify-email', {method: 'POST', body: {token}})
      .then((r) => setState({kind: 'done', linked: r.linked_orders}))
      .catch((e) => setState(e instanceof ApiError && e.kind === 'http' && e.status === 400 ? {kind: 'bad'} : {kind: 'error', message: errorText(e)}));
  }
  useEffect(() => {
    // Once only (StrictMode runs effects twice in development; the token is single-use-ish).
    if (sent.current) return;
    sent.current = true;
    verify();
  }, []);

  async function resend() {
    try {
      const r = await api<{status: string}>('/api/auth/verify-email/resend', {method: 'POST'});
      setResent(r.status === 'already_verified' ? 'Your email is already confirmed.' : 'We sent you a new link. Check your inbox.');
    } catch (e) {
      setResent(errorText(e));
    }
  }

  return (
    <SitePage narrow>
      {state.kind === 'working' && <Loading text="Confirming your email…" />}
      {state.kind === 'done' && (
        <Panel className="mt-4 p-6 text-center">
          <p className="text-[34px]" aria-hidden>✓</p>
          <h1 className="display text-[36px] leading-[1.02]">Email confirmed</h1>
          <p className="mt-2 text-[14.5px] text-ink/60">
            {state.linked > 0 ? `We added ${state.linked} earlier order${state.linked === 1 ? '' : 's'} placed with this email to your account.` : 'Thank you — your account is all set.'}
          </p>
          <a href="/account" className={`${btn.dark} mt-5`}>
            Go to my account
          </a>
        </Panel>
      )}
      {state.kind === 'bad' && (
        <Panel className="mt-4 p-6 text-center">
          <h1 className="display text-[34px] leading-[1.05]">This link has expired</h1>
          <p className="mt-2 text-[14.5px] text-ink/60">Confirmation links work for 48 hours. {isRegistered(me) ? 'Get a new one below.' : 'Log in to get a new one.'}</p>
          {isRegistered(me) ? (
            <button type="button" onClick={() => void resend()} className={`${btn.dark} mt-5`}>
              Send me a new link
            </button>
          ) : (
            <a href={`/login?next=${encodeURIComponent('/account')}`} className={`${btn.dark} mt-5`}>
              Log in
            </a>
          )}
          {resent && <p className="mt-3 text-[14px] text-ink/70">{resent}</p>}
        </Panel>
      )}
      {state.kind === 'error' && <ErrorNote message={state.message} onRetry={verify} className="mt-4" />}
    </SitePage>
  );
}

// ------------------------------------------------------------------ my account

const STATUS_WORDS: Record<string, string> = {
  draft: 'Waiting for photo',
  processing: 'Checking photo',
  reupload_requested: 'Needs a new photo',
  ready_for_payment: 'Awaiting payment',
  payment_failed: 'Awaiting payment',
  pending_payment: 'Awaiting payment',
  needs_review: 'Being reviewed',
  paid: 'Being reviewed',
  refunded: 'Refunded',
  cancelled: 'Cancelled',
};
const statusWords = (o: Order) => (o.status === 'paid' && o.released ? 'Ready' : (STATUS_WORDS[o.status] ?? o.status));

const REASONS: Record<string, string> = {
  earned_on_payment: 'Earned',
  redeemed: 'Used',
  refund_reversal: 'Refund (earned points removed)',
  refund_return: 'Refund (used points returned)',
};

export function AccountPage() {
  const [me] = useMe();
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [points, setPoints] = useState<Points | null>(null);
  const [error, setError] = useState<string | null>(null);

  function load() {
    setError(null);
    Promise.all([api<Order[]>('/api/orders'), api<Points>('/api/me/points')])
      .then(([o, p]) => {
        setOrders(o);
        setPoints(p);
      })
      .catch((e) => setError(errorText(e)));
  }
  useEffect(() => {
    if (isRegistered(me)) load();
  }, [me]);

  async function logout() {
    await api('/api/auth/logout', {method: 'POST'}).catch(() => undefined);
    location.href = '/';
  }

  if (me === 'loading') return <SitePage><Loading /></SitePage>;
  if (!isRegistered(me)) {
    // Not logged in, or only a guest session from an order on this browser.
    return (
      <SitePage narrow>
        <Panel className="mt-4 p-6 text-center">
          <h1 className="display text-[34px] leading-[1.05]">Your account</h1>
          <p className="mt-2 text-[14.5px] text-ink/60">Log in to see your orders and reward points.</p>
          <div className="mt-5 flex flex-col gap-2">
            <a href="/login?next=%2Faccount" className={btn.dark}>
              Log in
            </a>
            <a href="/register?next=%2Faccount" className={btn.ghost}>
              Create an account
            </a>
          </div>
        </Panel>
      </SitePage>
    );
  }

  return (
    <SitePage>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="display text-[clamp(34px,4vw,46px)] leading-[1.02]">Hello{me.name ? `, ${me.name.split(' ')[0]}` : ''}</h1>
          <p className="mt-1 text-[14px] text-ink/55">{me.email}</p>
        </div>
        <button type="button" onClick={() => void logout()} className={btn.ghost}>
          Log out
        </button>
      </div>
      {!me.email_verified && (
        <p className="mt-4 rounded-[14px] bg-amber-50 px-4 py-3 text-[14px] text-amber-950">
          Please confirm your email — we sent you a link. It also adds orders you placed as a guest to this account.
        </p>
      )}
      {error && <ErrorNote message={error} onRetry={load} className="mt-4" />}

      <div className="mt-6 grid gap-5 md:grid-cols-[minmax(0,1fr)_300px] md:items-start">
        <section aria-labelledby="orders-h">
          <h2 id="orders-h" className="text-[13px] font-semibold text-ink/55 uppercase">
            Your orders
          </h2>
          {!orders ? (
            !error && <Loading />
          ) : orders.length === 0 ? (
            <Panel className="mt-2 p-5 text-[14.5px] text-ink/60">
              No orders yet.{' '}
              <a href="/start.html" className="font-semibold text-paraiba-deep">
                Make your first photo →
              </a>
            </Panel>
          ) : (
            <ul className="mt-2 flex flex-col gap-2">
              {orders.map((o) => (
                <li key={o.id}>
                  <a href={orderUrl(o.id)} className="flex items-center justify-between gap-3 rounded-[16px] border border-ink/10 bg-bone/70 px-4 py-3 hover:border-ink/25">
                    <span className="min-w-0">
                      <span className="block truncate text-[15px] font-semibold">{o.document_name}</span>
                      <span className="block text-[12.5px] text-ink/55">
                        #{o.id.slice(0, 8).toUpperCase()} · {new Date(o.created_at).toLocaleDateString('en-AE', {day: 'numeric', month: 'short', year: 'numeric'})}
                      </span>
                    </span>
                    <span className="shrink-0 text-right text-[13px]">
                      <span className="block font-semibold">{statusWords(o)}</span>
                      <span className="block text-ink/55">{aed(o.paid_at ? o.amount_due_aed : o.price_aed)}</span>
                    </span>
                  </a>
                </li>
              ))}
            </ul>
          )}
        </section>

        <Panel className="p-5">
          <h2 className="text-[13px] font-semibold text-ink/55 uppercase">Reward points</h2>
          <p className="display mt-1 text-[44px] leading-none" data-testid="points-balance">
            {points?.balance ?? '–'}
          </p>
          {points && (
            <p className="mt-1 text-[13px] text-ink/55">
              Worth {aed(points.balance * Number(points.point_value_aed))} · use up to {points.max_redeem_pct}% of an order's price
            </p>
          )}
          {points && points.history.length > 0 && (
            <ul className="mt-3 space-y-1 border-t border-ink/10 pt-3 text-[13px]">
              {points.history.slice(0, 8).map((h, i) => (
                <li key={i} className="flex justify-between gap-3">
                  <span className="text-ink/65">{REASONS[h.reason] ?? h.reason}</span>
                  <span className={h.delta >= 0 ? 'text-paraiba-deep' : 'text-ink/70'}>
                    {h.delta > 0 ? '+' : ''}
                    {h.delta}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>
    </SitePage>
  );
}
