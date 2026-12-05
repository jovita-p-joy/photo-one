/** Shapes of the admin API (backend/app/routers/admin.py). Money is a decimal string. */

export type OrderRow = {
  id: string;
  status: string;
  verdict: 'pass' | 'warn' | 'fail' | null;
  document_slug: string;
  document_name: string;
  customer_email: string;
  customer_is_guest: boolean;
  price_aed: string;
  amount_due_aed: string;
  points_redeemed: number;
  created_at: string;
  paid_at: string | null;
  released_at: string | null;
  needs_refund: boolean;
};

export type OrderList = {total: number; items: OrderRow[]};

export type AdminCheck = {
  id: string;
  level: 'pass' | 'warn' | 'fail';
  passed: boolean;
  value: unknown;
  threshold: unknown;
  message_for_user: string;
};

export type AdminFile = {
  id: string;
  kind: 'original' | 'mask' | 'processed' | 'preview_watermarked' | 'print_sheet' | 'debug';
  output_id: string | null;
  format: string;
  attempt: number;
  width_px: number | null;
  height_px: number | null;
  size_kb: number | null;
  url: string;
};

export type AdminPayment = {
  id: string;
  provider: string;
  provider_payment_id: string;
  amount_aed: string;
  points_redeemed: number;
  status: string;
  needs_refund: boolean;
  is_test: boolean;
  created_at: string;
};

export type OrderDetail = {
  order: OrderRow;
  subject: string | null;
  declarations: Record<string, unknown> | null;
  rule_version: number;
  attempt: number | null;
  approved: {by: string; at: string} | null;
  can_override_fail: boolean;
  report: {status: string; verdict: string} | null;
  checks: AdminCheck[];
  files: AdminFile[];
  debug_image: string | null;
  payments: AdminPayment[];
  reviews: {decision: string; note: string | null; admin_id: string; created_at: string}[];
  points: {delta: number; reason: string; created_at: string}[];
  emails: {template: string; to: string; status: string; error: string | null; created_at: string; sent_at: string | null}[];
};

export type Stats = {
  day: string;
  orders_today: number;
  waiting_review: number;
  failed_photos: number;
  paid_today_aed: string;
  paid_total_aed: string;
};

export type DocumentRow = {
  slug: string;
  name: string;
  doc_type: string;
  country_code: string;
  current_version: number;
  needs_confirmation: boolean;
  is_active: boolean;
  edited_by_admin: boolean;
  updated_at: string | null;
  price_aed: string;
};

/** A rule is free JSON for the editor; the form only touches the fields it knows. */
export type Rule = Record<string, unknown>;

export type RuleVersion = {version: number; changed_by: string | null; change_note: string | null; created_at: string; rule: Rule};

export type DocumentView = {slug: string; name: string; current_version: number; rule: Rule; versions: RuleVersion[]};

export type SettingsValues = {
  prices: {default: string; by_document: Record<string, string>};
  reward_rules: {earn_per_aed: string; point_value_aed: string; max_redeem_pct: number};
  review_warn_before_release: boolean;
  download_link_days: number;
};

export type SettingsView = {values: SettingsValues; effective_prices: Record<string, string>};

export type AuditEntry = {
  id: number;
  admin_email: string;
  action: string;
  target_type: string;
  target_id: string;
  before: unknown;
  after: unknown;
  note: string | null;
  created_at: string;
};

export const ORDER_STATUSES = [
  'draft',
  'processing',
  'needs_review',
  'reupload_requested',
  'ready_for_payment',
  'pending_payment',
  'paid',
  'payment_failed',
  'cancelled',
  'refunded',
] as const;
