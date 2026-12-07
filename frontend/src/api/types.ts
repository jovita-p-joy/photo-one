/** Shapes returned by the FastAPI backend (backend/app/routers/*). Money comes as strings ("35.00"). */

export type Verdict = 'pass' | 'warn' | 'fail';
export type Level = 'pass' | 'warn' | 'fail';

export type OrderStatus =
  | 'draft'
  | 'processing'
  | 'ready_for_payment'
  | 'reupload_requested'
  | 'pending_payment'
  | 'payment_failed'
  | 'needs_review'
  | 'paid'
  | 'refunded'
  | 'cancelled';

export type BackendSubject = 'adult' | 'child' | 'infant';

export type Declarations = {
  religious_head_covering: boolean;
  medical_head_covering: boolean;
  medical_glasses: boolean;
  wheelchair: boolean;
};

export type Order = {
  id: string;
  status: OrderStatus;
  country_code: string;
  document_slug: string;
  document_name: string;
  subject: BackendSubject;
  declarations: Declarations;
  price_aed: string;
  points_redeemed: number;
  amount_due_aed: string;
  verdict: Verdict | null;
  released: boolean;
  created_at: string;
  paid_at: string | null;
  latest_photo_id: string | null;
};

export type Check = {
  id: string;
  passed: boolean;
  level: Level;
  value: unknown;
  threshold: unknown;
  message_for_user: string;
};

export type Report = {
  status: 'final' | 'preview' | 'none';
  verdict: Verdict;
  document: string;
  checks: Check[];
  /** Only the checks the customer must act on (warn/fail), already in plain words. */
  messages: {id: string; level: Level; message_for_user: string}[];
};

export type JobStatus = 'queued' | 'processing' | 'done' | 'failed';

export type PhotoStatus = {
  photo_id: string;
  order_id: string;
  job: {status: JobStatus; attempts: number; error: string | null} | null;
  report: Report | null;
};

export type Upload = {photo_id: string; order_id: string; attempt: number; job_status: string};

export type FileOut = {
  id: string;
  kind: 'preview' | 'final';
  output_id: string | null;
  format: 'jpg' | 'png' | 'pdf' | string;
  width_px: number | null;
  height_px: number | null;
  /** Signed and short-lived (expires_in_s): fetch the list again rather than keeping it. */
  url: string;
  expires_in_s: number;
};

/**
 * Head-size guide lines of one output, as fractions of its height (0 = top edge, 1 = bottom).
 * The head top must lie between top_min and top_max; top and chin are where they were measured.
 */
export type Guide = {top_min: number; top_max: number; top: number; chin: number};

export type Files = {
  order_status: OrderStatus;
  paid: boolean;
  previews: FileOut[];
  finals: FileOut[];
  /** output_id -> guides; {} for photos checked before guides existed. */
  guides: Record<string, Guide>;
};

export type Checkout = {redirect_url: string; amount_due_aed: string; points_redeemed: number; payment_id: string};

export type User = {id: string; email: string; name: string | null; role: string; is_guest: boolean; email_verified: boolean};

export type Points = {
  balance: number;
  history: {delta: number; reason: string; order_id: string | null; created_at: string}[];
  point_value_aed: string;
  max_redeem_pct: number;
};

export type ApiCountry = {code: string; name: string; documents: {slug: string; name: string; doc_type: string}[]};
