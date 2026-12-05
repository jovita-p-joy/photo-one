import {useCallback, useEffect, useState} from 'react';
import {api, ApiError, errorText} from '../api/client';
import {pollPhoto} from '../api/poll';
import type {Files, Order, PhotoStatus, Report} from '../api/types';
import {readOrderId, saveOrderId} from '../flow/order';
import {cameraUrl, orderUrl, outputName, payUrl} from '../flow/links';
import {btn, ErrorNote, FlowPage, Loading, Panel} from '../ui/kit';

const orderId = readOrderId();
const photoParam = new URLSearchParams(location.search).get('photo');

type Data = {order: Order; report: Report | null; jobError: string | null; files: Files};

/** Orders in these states can go on to payment (an admin may also have approved a failed photo). */
const PAYABLE = ['ready_for_payment', 'payment_failed', 'pending_payment'];

/**
 * Step 3: the server's verdict on the photo.
 * pass / warn -> watermarked preview(s), any warnings, "Continue to payment".
 * fail        -> what to fix (each customer message), the preview, a big "Retake photo".
 * Only watermarked previews are shown here (CLAUDE.md rule 2): the finals come after payment.
 */
export function CheckPage() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lost, setLost] = useState(false);

  const load = useCallback(async (signal?: AbortSignal) => {
    if (!orderId) return;
    setError(null);
    try {
      const order = await api<Order>(`/api/orders/${orderId}`, {signal});
      saveOrderId(order.id);
      const photoId = photoParam ?? order.latest_photo_id;
      let status: PhotoStatus | null = null;
      if (photoId) {
        // Usually already done (the camera page waited); after a reload it may still be running.
        status = await pollPhoto(photoId, (n) => setLost(n.connectionLost), signal);
      }
      const files = await api<Files>(`/api/orders/${orderId}/files`, {signal});
      // The order again: its status changed when the worker finished.
      const fresh = await api<Order>(`/api/orders/${orderId}`, {signal});
      setData({order: fresh, report: status?.report ?? null, jobError: status?.job?.status === 'failed' ? status.job.error : null, files});
    } catch (e) {
      if ((e as Error).name === 'AbortError') return;
      setError(e instanceof ApiError && e.status === 404 ? 'We could not find this order. Open it from the same browser you started on, or log in.' : errorText(e));
    }
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    void load(ctrl.signal);
    return () => ctrl.abort();
  }, [load]);

  const back = data ? cameraUrl(data.order) : '/start.html';
  return (
    <FlowPage step={2} backHref={back} backLabel="← Back to camera">
      {!orderId ? (
        <NoOrder />
      ) : error ? (
        <ErrorNote message={error} onRetry={() => void load()} className="mt-4" />
      ) : !data ? (
        <>
          <Loading text="Checking your photo…" />
          {lost && <p className="text-center text-[13.5px] text-amber-800">Connection lost — still trying to reach our server…</p>}
        </>
      ) : (
        <Verdict data={data} />
      )}
    </FlowPage>
  );
}

function NoOrder() {
  return (
    <Panel className="mx-auto mt-6 max-w-[520px] p-6 text-center">
      <h1 className="display text-[34px] leading-[1.05]">Start with your document</h1>
      <p className="mt-2 text-[14.5px] text-ink/60">We couldn't find a photo to check on this page.</p>
      <a href="/start.html" className={`${btn.dark} mt-5`}>
        ← Choose a document
      </a>
    </Panel>
  );
}

function Verdict({data}: {data: Data}) {
  const {order, report, jobError, files} = data;
  // Already past this step (paid, in review, …): the order page says where it stands.
  if (!PAYABLE.includes(order.status) && order.status !== 'reupload_requested' && order.status !== 'draft') {
    return (
      <Panel className="mx-auto mt-6 max-w-[520px] p-6 text-center">
        <h1 className="display text-[34px] leading-[1.05]">This order has moved on</h1>
        <p className="mt-2 text-[14.5px] text-ink/60">See where it stands on your order page.</p>
        <a href={orderUrl(order.id)} className={`${btn.dark} mt-5`}>
          Open my order
        </a>
      </Panel>
    );
  }
  const payable = PAYABLE.includes(order.status);
  const verdict = jobError ? 'fail' : (report?.verdict ?? order.verdict ?? 'fail');
  const fail = !payable || verdict === 'fail';
  const messages = report?.messages ?? [];
  const problems = messages.filter((m) => m.level === 'fail');
  const warnings = messages.filter((m) => m.level === 'warn');
  const passedCount = report?.checks.filter((c) => c.level === 'pass').length ?? 0; // warn counts as "notes", not passed

  return (
    <div className="grid gap-5 md:grid-cols-[minmax(0,1fr)_minmax(0,360px)] md:items-start">
      <div className="md:order-2">
        <VerdictHeading fail={fail} warn={verdict === 'warn'} docName={order.document_name} />
        {jobError && <ErrorNote message={jobError} className="mt-4" />}

        {fail && problems.length > 0 && (
          <MessageList title="What to fix" items={problems.map((m) => m.message_for_user)} tone="fail" />
        )}
        {warnings.length > 0 && <MessageList title={fail ? 'Also worth fixing' : 'Good to know'} items={warnings.map((m) => m.message_for_user)} tone="warn" />}
        {report && passedCount > 0 && (
          <p className="mt-3 flex items-center gap-2 text-[13.5px] text-ink/60">
            <span className="text-paraiba-deep" aria-hidden>✓</span>
            {passedCount} of {report.checks.length} checks passed
          </p>
        )}

        <div className="mt-5 flex flex-col gap-2 max-md:hidden">
          <Actions order={order} fail={fail} />
        </div>
      </div>

      <Previews files={files} />

      {/* On phones the buttons come after the preview, within thumb reach. */}
      <div className="flex flex-col gap-2 md:hidden">
        <Actions order={order} fail={fail} />
      </div>
    </div>
  );
}

function VerdictHeading({fail, warn, docName}: {fail: boolean; warn: boolean; docName: string}) {
  return (
    <>
      <p className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-[13px] font-semibold ${fail ? 'bg-red-100 text-red-900' : warn ? 'bg-amber-100 text-amber-900' : 'bg-paraiba/15 text-paraiba-deep'}`}>
        <span aria-hidden>{fail ? '✗' : warn ? '!' : '✓'}</span>
        {fail ? 'Needs a new photo' : warn ? 'Accepted, with notes' : 'Passed all checks'}
      </p>
      <h1 className="display mt-2 text-[clamp(32px,4vw,44px)] leading-[1.02]">
        {fail ? (
          <>
            Let's take <em className="text-paraiba-deep">another</em> one
          </>
        ) : (
          <>
            Your photo looks <em className="text-paraiba-deep">great</em>
          </>
        )}
      </h1>
      <p className="mt-1.5 text-[14.5px] text-ink/60">
        {fail
          ? `This photo would likely be refused for your ${docName}. Fix the points below and retake it — it's free.`
          : warn
            ? `It meets the ${docName} rules. Our team takes a quick look after payment before you download.`
            : `It meets the ${docName} rules. Pay to download it without the watermark.`}
      </p>
    </>
  );
}

function MessageList({title, items, tone}: {title: string; items: string[]; tone: 'fail' | 'warn'}) {
  return (
    <div className={`mt-4 rounded-[16px] border px-4 py-3 ${tone === 'fail' ? 'border-red-200 bg-red-50' : 'border-amber-200 bg-amber-50'}`}>
      <h2 className={`text-[14px] font-semibold ${tone === 'fail' ? 'text-red-950' : 'text-amber-950'}`}>{title}</h2>
      <ul className="mt-1.5 space-y-1.5">
        {items.map((t) => (
          <li key={t} className={`flex gap-2.5 text-[14.5px] leading-[1.4] ${tone === 'fail' ? 'text-red-950' : 'text-amber-950'}`}>
            <span className={`mt-0.5 grid size-5 shrink-0 place-items-center rounded-full text-[11px] font-bold text-white ${tone === 'fail' ? 'bg-red-600' : 'bg-amber-500'}`} aria-hidden>
              {tone === 'fail' ? '✗' : '!'}
            </span>
            {t}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Actions({order, fail}: {order: Order; fail: boolean}) {
  if (fail) {
    return (
      <a href={cameraUrl(order, true)} className={`${btn.dark} min-h-14 text-[16.5px]`}>
        Retake photo
      </a>
    );
  }
  return (
    <>
      <a href={payUrl(order.id)} className={`${btn.primary} min-h-14 text-[16.5px]`}>
        Continue to payment →
      </a>
      <a href={cameraUrl(order)} className={btn.ghost}>
        Take a different photo
      </a>
    </>
  );
}

function Previews({files}: {files: Files}) {
  if (files.previews.length === 0) {
    return (
      <Panel className="grid min-h-[220px] place-items-center p-6 text-center text-[14px] text-ink/55 md:order-1">
        No preview for this photo — we couldn't find a face to crop around.
      </Panel>
    );
  }
  return (
    <Panel className="p-3 md:order-1">
      <ul className={`grid gap-3 ${files.previews.length > 1 ? 'grid-cols-2' : ''}`}>
        {files.previews.map((f) => (
          <li key={f.id} className="flex flex-col items-center">
            <img
              src={f.url}
              alt={`Preview: ${outputName(f.output_id)} (watermarked)`}
              width={f.width_px ?? undefined}
              height={f.height_px ?? undefined}
              className="h-auto max-h-[min(56svh,520px)] w-auto max-w-full rounded-[10px] bg-white object-contain shadow-sm"
            />
            <span className="mt-1.5 text-[12.5px] text-ink/55">{outputName(f.output_id)}</span>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-center text-[12px] text-ink/45">Preview — the watermark is removed after payment.</p>
    </Panel>
  );
}
