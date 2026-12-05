import {useCallback, useEffect, useState} from 'react';
import {api, ApiError, errorText} from '../api/client';
import type {Checkout, Order, Points} from '../api/types';
import {isRegistered, useMe} from '../api/useMe';
import {checkUrl, orderUrl} from '../flow/links';
import {readOrderId} from '../flow/order';
import {aed, btn, ErrorNote, FlowPage, Loading, Panel, Spinner} from '../ui/kit';

const orderId = readOrderId();
const PAYABLE = ['ready_for_payment', 'payment_failed', 'pending_payment'];

/**
 * Step 4: price, optional reward points (registered customers), then off to the payment page
 * (the mock page in test mode, Ziina's hosted checkout later). The order becomes paid only via
 * the provider's signed webhook (CLAUDE.md rule 3); this page never marks anything as paid.
 */
export function PayPage() {
  const [order, setOrder] = useState<Order | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [me] = useMe();
  const [points, setPoints] = useState<Points | null>(null);
  const [use, setUse] = useState(0);
  const [busy, setBusy] = useState(false);
  const [payError, setPayError] = useState<string | null>(null);
  // The server's own limit, learned from a too_many_points answer (e.g. points held by another checkout).
  const [serverMax, setServerMax] = useState<number | null>(null);

  const load = useCallback(() => {
    if (!orderId) return;
    setError(null);
    api<Order>(`/api/orders/${orderId}`)
      .then(setOrder)
      .catch((e) => setError(e instanceof ApiError && e.status === 404 ? 'We could not find this order. Open it from the same browser you started on, or log in.' : errorText(e)));
  }, []);
  useEffect(load, [load]);

  useEffect(() => {
    if (isRegistered(me)) api<Points>('/api/me/points').then(setPoints).catch(() => setPoints(null));
  }, [me]);

  // Most points usable: the balance, capped at max_redeem_pct of the price (rounded down).
  const value = Number(points?.point_value_aed ?? 0);
  const cap = order && points && value > 0 ? Math.floor((Number(order.price_aed) * points.max_redeem_pct) / 100 / value) : 0;
  const maxUse = Math.max(0, Math.min(points?.balance ?? 0, cap, serverMax ?? Infinity));
  const pointsUsed = Math.min(use, maxUse);
  const due = order ? Math.max(0, Number(order.price_aed) - pointsUsed * value) : 0;

  async function pay() {
    if (!order || busy) return;
    setBusy(true);
    setPayError(null);
    try {
      const co = await api<Checkout>(`/api/orders/${order.id}/checkout`, {method: 'POST', body: {points: pointsUsed}});
      location.href = co.redirect_url; // provider page; it sends the customer back to /orders/{id}
    } catch (e) {
      setBusy(false);
      if (e instanceof ApiError && e.code === 'too_many_points') {
        const max = Number((e.detail as {max_points?: number}).max_points ?? 0);
        setServerMax(max);
        setUse(max);
      }
      setPayError(e instanceof ApiError && e.code === 'provider_unavailable' ? 'Payments are not available right now. Please try again in a few minutes.' : errorText(e));
    }
  }

  if (!orderId) {
    return (
      <FlowPage step={3} backHref="/start.html" backLabel="← Start">
        <ErrorNote message="We couldn't find an order to pay for on this page." className="mt-4" />
      </FlowPage>
    );
  }
  return (
    <FlowPage step={3} backHref={checkUrl(orderId)} backLabel="← Back to check">
      {error ? (
        <ErrorNote message={error} onRetry={load} className="mt-4" />
      ) : !order ? (
        <Loading />
      ) : !PAYABLE.includes(order.status) ? (
        <NotPayable order={order} />
      ) : (
        <div className="mx-auto mt-2 max-w-[520px]">
          <h1 className="display text-[clamp(32px,4vw,44px)] leading-[1.02]">
            Pay & <em className="text-paraiba-deep">download</em>
          </h1>
          <p className="mt-1.5 text-[14.5px] text-ink/60">
            {order.document_name} photo · order #{order.id.slice(0, 8).toUpperCase()}
          </p>
          {order.status === 'payment_failed' && <ErrorNote message="Your last payment didn't go through. You can try again — you have not been charged." className="mt-4" />}

          <Panel className="mt-4 p-5">
            <dl className="grid grid-cols-[1fr_auto] gap-y-1.5 text-[15px]">
              <dt className="text-ink/60">Digital file + print sheet</dt>
              <dd className="text-right">{aed(order.price_aed)}</dd>
              {pointsUsed > 0 && (
                <>
                  <dt className="text-ink/60">Reward points ({pointsUsed})</dt>
                  <dd className="text-right text-paraiba-deep">−{aed(pointsUsed * value)}</dd>
                </>
              )}
              <dt className="mt-1.5 border-t border-ink/10 pt-2 font-semibold">You pay</dt>
              <dd className="mt-1.5 border-t border-ink/10 pt-2 text-right text-[20px] font-semibold">{aed(due)}</dd>
            </dl>

            {isRegistered(me) && points && (
              <div className="mt-4 rounded-[14px] bg-paraiba/8 px-4 py-3">
                <p className="text-[14px] font-semibold">
                  You have {points.balance} reward point{points.balance === 1 ? '' : 's'}
                  <span className="font-normal text-ink/55"> · 1 point = {aed(value)}</span>
                </p>
                {maxUse > 0 ? (
                  <label className="mt-2 block text-[13.5px] text-ink/70">
                    Use {pointsUsed} point{pointsUsed === 1 ? '' : 's'} (up to {maxUse})
                    <input type="range" min={0} max={maxUse} step={1} value={pointsUsed} onChange={(e) => setUse(Number(e.target.value))} className="mt-1 w-full accent-paraiba-deep" />
                  </label>
                ) : (
                  <p className="mt-1 text-[13px] text-ink/55">You earn points with every paid order — use them next time.</p>
                )}
              </div>
            )}
            {me === null && (
              <p className="mt-3 text-[13px] text-ink/55">
                <a href={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} className="font-semibold text-paraiba-deep underline-offset-2 hover:underline">
                  Log in
                </a>{' '}
                to use or collect reward points.
              </p>
            )}

            {payError && <ErrorNote message={payError} className="mt-4" />}
            <button type="button" onClick={() => void pay()} disabled={busy} className={`${btn.primary} mt-4 min-h-14 w-full gap-2 text-[16.5px]`}>
              {busy && <Spinner className="size-4 border-ink border-t-transparent" />}
              {busy ? 'Opening secure payment…' : `Pay ${aed(due)}`}
            </button>
            <p className="mt-2 text-center text-[12px] text-ink/45">Test mode: no real money is taken.</p>
          </Panel>
        </div>
      )}
    </FlowPage>
  );
}

function NotPayable({order}: {order: Order}) {
  const needsPhoto = order.status === 'reupload_requested' || order.status === 'draft' || order.status === 'processing';
  return (
    <Panel className="mx-auto mt-6 max-w-[520px] p-6 text-center">
      <h1 className="display text-[34px] leading-[1.05]">{needsPhoto ? 'Your photo comes first' : 'Nothing to pay'}</h1>
      <p className="mt-2 text-[14.5px] text-ink/60">{needsPhoto ? 'This order needs a photo that passes the checks before payment.' : 'This order is already paid or closed.'}</p>
      <a href={needsPhoto ? checkUrl(order.id) : orderUrl(order.id)} className={`${btn.dark} mt-5`}>
        {needsPhoto ? 'See the photo check' : 'Open my order'}
      </a>
    </Panel>
  );
}
