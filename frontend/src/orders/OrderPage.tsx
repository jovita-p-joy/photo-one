import {useCallback, useEffect, useRef, useState} from 'react';
import {api, ApiError, errorText} from '../api/client';
import {sleep} from '../api/poll';
import type {FileOut, Files, Order} from '../api/types';
import {cameraUrl, checkUrl, outputName, payUrl} from '../flow/links';
import {orderIdFromPath, saveOrderId} from '../flow/order';
import {aed, btn, ErrorNote, Loading, Panel, SitePage, Spinner} from '../ui/kit';
import {PreviewGallery} from '../ui/PreviewViewer';

const orderId = orderIdFromPath();

/** What the customer sees for each order status, in plain words. */
type View = {tone: 'wait' | 'act' | 'done' | 'off'; title: string; body: string};

function viewOf(o: Order): View {
  if (o.status === 'paid' && o.released) return {tone: 'done', title: 'Ready to download', body: 'Your photo is ready. Download the files below — we also emailed you a link.'};
  switch (o.status) {
    case 'draft':
      return {tone: 'act', title: 'Waiting for your photo', body: 'Take or upload your photo to continue.'};
    case 'processing':
      return {tone: 'wait', title: 'Checking your photo', body: 'This takes a few seconds. This page updates by itself.'};
    case 'reupload_requested':
      return {tone: 'act', title: 'Needs a new photo', body: "Your photo didn't pass the checks. Retaking it is free."};
    case 'ready_for_payment':
      return {tone: 'act', title: 'Awaiting payment', body: 'Your photo passed the checks. Pay to download it without the watermark.'};
    case 'payment_failed':
      return {tone: 'act', title: 'Awaiting payment', body: "Your last payment didn't go through — you have not been charged. You can try again."};
    case 'pending_payment':
      return {tone: 'wait', title: 'Awaiting payment', body: "If you've just paid, this updates in a moment. Otherwise you can finish paying below."};
    case 'paid': // paid but not released yet: the final photo is being made (render_final job)
      return {tone: 'wait', title: 'Preparing your final photo', body: 'Thanks for paying! We are making your final, full-quality photo (about 2–3 minutes). This page updates by itself, and we will email you when it is ready.'};
    case 'needs_review':
      return {tone: 'wait', title: 'Being reviewed', body: "Thanks for paying! Our team is giving your photo a quick check. We'll email you as soon as it's ready — usually within a few hours."};
    case 'refunded':
      return {tone: 'off', title: 'Refunded', body: 'This order was refunded. Contact us if you have any questions.'};
    default:
      return {tone: 'off', title: 'Closed', body: 'This order is closed.'};
  }
}

/** Statuses that change by themselves (the worker, the payment webhook, an admin): keep polling. */
const MOVING = ['processing', 'pending_payment', 'needs_review', 'paid'];

/**
 * /orders/{id}: the page every email links to. Status in plain words; download buttons once the
 * order is paid and released. The file links are signed for 5 minutes only (CLAUDE.md rule 4),
 * so each button asks for a fresh list before downloading.
 */
export function OrderPage() {
  const [order, setOrder] = useState<Order | null>(null);
  const [files, setFiles] = useState<Files | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [lost, setLost] = useState(false);
  const stopRef = useRef<AbortController | null>(null);

  const watch = useCallback(async () => {
    if (!orderId) return;
    stopRef.current?.abort();
    const ctrl = new AbortController();
    stopRef.current = ctrl;
    setError(null);
    let delay = 1500;
    let seen = false; // shown at least once: a later network drop keeps it on screen
    for (;;) {
      try {
        const o = await api<Order>(`/api/orders/${orderId}`, {signal: ctrl.signal});
        saveOrderId(o.id);
        setOrder(o);
        seen = true;
        setLost(false);
        if (o.latest_photo_id) {
          setFiles(await api<Files>(`/api/orders/${orderId}/files`, {signal: ctrl.signal}));
        }
        if (!MOVING.includes(o.status) || o.released) return;
      } catch (e) {
        if ((e as Error).name === 'AbortError') return;
        // No answer: keep the last known state on screen and keep trying.
        if (e instanceof ApiError && e.kind === 'offline' && seen) setLost(true);
        else return setError(e as Error);
      }
      try {
        await sleep(delay, ctrl.signal);
      } catch {
        return;
      }
      delay = Math.min(delay * 1.5, 15_000);
    }
  }, []);

  useEffect(() => {
    void watch();
    return () => stopRef.current?.abort();
  }, [watch]);

  return (
    <SitePage>
      {!orderId ? (
        <ErrorNote message="This link doesn't look right. Open your order from the email we sent, or from your account." className="mt-4" />
      ) : error ? (
        <OrderError error={error} onRetry={() => void watch()} />
      ) : !order ? (
        <Loading text="Loading your order…" />
      ) : (
        <OrderView order={order} files={files} lost={lost} />
      )}
    </SitePage>
  );
}

function OrderError({error, onRetry}: {error: Error; onRetry: () => void}) {
  const status = error instanceof ApiError ? error.status : 0;
  if (status === 401 || status === 403 || status === 404) {
    // Not this browser's order (or the session is gone): logging in links it to the account.
    return (
      <Panel className="mx-auto mt-6 max-w-[520px] p-6 text-center">
        <h1 className="display text-[34px] leading-[1.05]">We can't show this order here</h1>
        <p className="mt-2 text-[14.5px] leading-[1.5] text-ink/60">
          Open it in the browser you used to place it, or log in to the account with the same email address.
        </p>
        <a href={`/login?next=${encodeURIComponent(location.pathname)}`} className={`${btn.dark} mt-5`}>
          Log in
        </a>
      </Panel>
    );
  }
  return <ErrorNote message={errorText(error)} onRetry={onRetry} className="mt-4" />;
}

function OrderView({order, files, lost}: {order: Order; files: Files | null; lost: boolean}) {
  const v = viewOf(order);
  const badge = {wait: 'bg-amber-100 text-amber-900', act: 'bg-ink text-bone', done: 'bg-paraiba/15 text-paraiba-deep', off: 'bg-ink/8 text-ink/60'}[v.tone];
  return (
    <div className="grid gap-5 md:grid-cols-[minmax(0,1fr)_300px] md:items-start">
      <div>
        <p className="text-[13px] font-medium text-ink/50">
          Order #{order.id.slice(0, 8).toUpperCase()} · {order.document_name}
        </p>
        <p className={`mt-3 inline-flex items-center gap-2 rounded-full px-3 py-1 text-[13px] font-semibold ${badge}`} data-testid="order-status">
          {v.tone === 'wait' && <Spinner className="size-3.5 border-2" />}
          {v.title}
        </p>
        <h1 className="display mt-2 text-[clamp(32px,4vw,46px)] leading-[1.02]">{v.title}</h1>
        <p className="mt-1.5 max-w-[56ch] text-[15px] leading-[1.5] text-ink/65">{v.body}</p>
        {lost && <p className="mt-2 text-[13.5px] text-amber-800">Connection lost — still trying to reach our server…</p>}

        <div className="mt-5 flex flex-col gap-2 sm:flex-row">
          <NextStep order={order} />
        </div>

        {order.released && files && <Downloads orderId={order.id} finals={files.finals} />}
      </div>

      <Panel className="p-5">
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-[13.5px]">
          <dt className="text-ink/50">Document</dt>
          <dd className="text-right">{order.document_name}</dd>
          <dt className="text-ink/50">Ordered</dt>
          <dd className="text-right">{new Date(order.created_at).toLocaleDateString('en-AE', {day: 'numeric', month: 'short', year: 'numeric'})}</dd>
          <dt className="text-ink/50">Price</dt>
          <dd className="text-right">{aed(order.price_aed)}</dd>
          {order.points_redeemed > 0 && (
            <>
              <dt className="text-ink/50">Points used</dt>
              <dd className="text-right">{order.points_redeemed}</dd>
            </>
          )}
          {order.paid_at && (
            <>
              <dt className="text-ink/50">Paid</dt>
              <dd className="text-right">{aed(order.amount_due_aed)}</dd>
            </>
          )}
        </dl>
        {files && files.previews.length > 0 && !order.released && (
          <div className="mt-4">
            <PreviewGallery previews={files.previews} guides={files.guides ?? {}} compact />
          </div>
        )}
      </Panel>
    </div>
  );
}

function NextStep({order}: {order: Order}) {
  switch (order.status) {
    case 'draft':
      return <a href={cameraUrl(order)} className={btn.primary}>Take your photo</a>;
    case 'reupload_requested':
      return <a href={cameraUrl(order, true)} className={btn.dark}>Retake photo</a>;
    case 'ready_for_payment':
    case 'payment_failed':
    case 'pending_payment':
      return (
        <>
          <a href={payUrl(order.id)} className={btn.primary}>{order.status === 'pending_payment' ? 'Finish paying' : 'Continue to payment'}</a>
          <a href={checkUrl(order.id)} className={btn.ghost}>See the photo check</a>
        </>
      );
    default:
      return null;
  }
}

function Downloads({orderId, finals}: {orderId: string; finals: FileOut[]}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Fresh signed URL at click time (the ones on the page expire after 5 minutes).
  async function download(f: FileOut) {
    setBusy(f.id);
    setError(null);
    try {
      const list = await api<Files>(`/api/orders/${orderId}/files`);
      const fresh = list.finals.find((x) => x.id === f.id);
      if (!fresh) throw new Error('gone');
      const a = document.createElement('a');
      a.href = fresh.url; // served as an attachment, so the page stays where it is
      a.download = '';
      document.body.append(a);
      a.click();
      a.remove();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="mt-6" aria-labelledby="dl-heading">
      <h2 id="dl-heading" className="text-[13px] font-semibold text-ink/55 uppercase">
        Your files
      </h2>
      {error && <ErrorNote message={error} className="mt-2" />}
      <ul className="mt-2 grid gap-2 sm:grid-cols-2">
        {finals.map((f) => (
          <li key={f.id}>
            <button type="button" onClick={() => void download(f)} disabled={busy !== null} className={`${btn.primary} min-h-14 w-full justify-between gap-3 px-5 text-left`}>
              <span>
                <span className="block text-[15.5px]">Download {outputName(f.output_id).toLowerCase()}</span>
                <span className="block text-[12px] font-medium text-ink/60">
                  {f.format.toUpperCase()}
                  {f.width_px ? ` · ${f.width_px} × ${f.height_px} px` : ''}
                </span>
              </span>
              {busy === f.id ? <Spinner className="size-4 border-ink border-t-transparent" /> : <span aria-hidden>↓</span>}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
