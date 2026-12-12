/**
 * The document's rules, as far as the live camera guide needs them.
 * Read from the API (GET /api/documents/{slug}, proxied to FastAPI by Vite). If the API is not
 * running, a built-in copy of the seed rules (backend/engine/rules/*.json) is used instead, so the
 * camera still works; the page then says so.
 */
import type {Subject} from '../flow/selection';

/** The part of the API's Document model we read (same field names as the rule JSON). */
type ChildFlags = {eyes_open_required?: boolean | null; pose_relaxed?: boolean | null; gaze_relaxed?: boolean | null};
type RuleOutput = {
  kind: 'print' | 'digital';
  crop: boolean;
  width_mm?: number | null;
  height_mm?: number | null;
  dpi?: number | null;
  width_px?: number | null;
  height_px?: number | null;
  min_width_px?: number | null;
  min_height_px?: number | null;
};
/** Demo studio mode's framing (API field `studio`, from engine/config.py STUDIO_*). */
type StudioDoc = {
  head_pct: [number, number];
  head_pct_max: number;
  top_margin_pct: number;
  background: string;
  /** Guide frame width : height (3:4); oval = head at camera_head_pct of it. */
  aspect?: [number, number];
  camera_head_pct?: number;
  /** Head % of the CAMERA frame height below which "move closer", above which "move back". */
  closer_below_pct?: number;
  back_above_pct?: number;
  /** "Move back" unless the frame below the chin holds a portrait with the head at this %. */
  room_head_pct?: number;
};
export type RuleDoc = {
  slug: string;
  name: string;
  edits_allowed: boolean;
  background?: {target: string | null} | null;
  /** Set only when the API runs in demo studio mode. */
  studio?: StudioDoc | null;
  head: {top: 'hair' | 'crown'; height_pct: [number, number]};
  children: {under_10?: ChildFlags | null; under_6?: ChildFlags | null; under_1?: ChildFlags | null};
  outputs: RuleOutput[];
  customer_tips?: string[];
};

/** What the guide uses. */
export type GuideRules = {
  slug: string;
  name: string;
  /** Head height as % of the final photo's height: the middle of the document's range. */
  headPct: number;
  headPctRange: [number, number];
  /** Final photo width / height. */
  aspect: number;
  /** Height in pixels of the tallest output the server crops (print: mm at its dpi). The live
   *  guide checks the head has enough camera pixels for it. */
  outputHeightPx: number;
  editsAllowed: boolean;
  eyesOpenRequired: boolean;
  poseRelaxed: boolean;
  tips: string[];
  /** "api" = live rules from the server, "builtin" = the fallback copy below, "bundled" = the
   *  browser demo's copy of the rule JSON (src/try/rules.ts). */
  source: 'api' | 'builtin' | 'bundled';
  /** Demo studio mode: the server frames every photo as a studio portrait (head headPct of the
   *  photo, topMarginPct of it above the hair) instead of the document's head size, so the
   *  guide frames for that. null = normal document photo. */
  studio: {headPct: number; headPctMax: number; topMarginPct: number; closerPct: number; backPct: number; roomHeadPct: number} | null;
  /** The background the server puts behind the person (studio white, or the document's colour
   *  when it replaces the background), for the live studio preview. null = the real wall stays. */
  background: string | null;
};

const API_TIMEOUT_MS = 3000;

export async function loadRules(slug: string, subject: Subject): Promise<GuideRules | null> {
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), API_TIMEOUT_MS);
    const res = await fetch(`/api/documents/${encodeURIComponent(slug)}`, {signal: ctrl.signal});
    clearTimeout(timer);
    if (res.ok) return toGuide((await res.json()) as RuleDoc, subject, 'api');
    // 404 from FastAPI = unknown document. (A stopped API makes the Vite proxy answer 5xx.)
    if (res.status === 404 && res.headers.get('content-type')?.includes('json')) return null;
  } catch {
    // Network error or timeout: fall through to the built-in copy.
  }
  const doc = BUILTIN[slug];
  return doc ? toGuide(doc, subject, 'builtin') : null;
}

export function toGuide(doc: RuleDoc, subject: Subject, source: GuideRules['source']): GuideRules {
  // The photo's shape: the first output the server crops (print: mm, digital: px).
  const out = doc.outputs.find((o) => o.crop) ?? doc.outputs[0];
  const w = out.width_mm ?? out.width_px ?? out.min_width_px ?? 35;
  const h = out.height_mm ?? out.height_px ?? out.min_height_px ?? 45;

  // Age relaxations. A baby is also under 6 and under 10, so all three groups apply to a baby;
  // a child (under 10) gets only the under_10 group (they may be 6-9).
  const groups = subject === 'baby' ? [doc.children.under_10, doc.children.under_6, doc.children.under_1] : subject === 'child' ? [doc.children.under_10] : [];
  const flag = (k: keyof ChildFlags) => groups.map((g) => g?.[k]).find((v) => v != null);

  // Pixels the tallest cropped output needs (print without a dpi: 300, the usual print rule).
  const outputHeightPx = Math.max(
    0,
    ...doc.outputs.filter((o) => o.crop).map((o) => o.height_px ?? o.min_height_px ?? ((o.height_mm ?? 0) / 25.4) * (o.dpi ?? 300)),
  );

  const [lo, hi] = doc.head.height_pct;
  const studio = doc.studio
    ? {
        headPct: doc.studio.camera_head_pct ?? doc.studio.head_pct[0],
        headPctMax: doc.studio.head_pct_max,
        topMarginPct: doc.studio.top_margin_pct,
        closerPct: doc.studio.closer_below_pct ?? 20,
        backPct: doc.studio.back_above_pct ?? 50,
        roomHeadPct: doc.studio.room_head_pct ?? 42,
      }
    : null;
  // Studio: every photo is a 3:4 portrait, whatever the document's own size.
  const aspect = doc.studio?.aspect ? doc.studio.aspect[0] / doc.studio.aspect[1] : w / h;
  // Same condition as the server's background replacement (engine/checks.py background_notice).
  const background = doc.studio?.background ?? (doc.edits_allowed ? (doc.background?.target ?? null) : null);
  return {
    slug: doc.slug,
    name: doc.name,
    headPct: (lo + hi) / 2,
    headPctRange: [lo, hi],
    aspect,
    outputHeightPx,
    editsAllowed: doc.edits_allowed,
    eyesOpenRequired: flag('eyes_open_required') ?? true,
    poseRelaxed: Boolean(flag('pose_relaxed') || flag('gaze_relaxed')),
    tips: doc.customer_tips ?? [],
    source,
    studio,
    background,
  };
}

// ------------------------------------------------------------------ built-in fallback
// Copied from backend/engine/rules/*.json (only the fields above). The server's copy wins
// whenever it is reachable, so admin edits there are used as soon as the API runs.

const print = (width_mm: number, height_mm: number): RuleOutput => ({kind: 'print', crop: true, width_mm, height_mm, dpi: 300});
const digital = (width_px: number, height_px: number): RuleOutput => ({kind: 'digital', crop: true, width_px, height_px});

const BUILTIN: Record<string, RuleDoc> = Object.fromEntries(
  (
    [
      {slug: 'ae-visa', background: {target: '#FFFFFF'}, name: 'UAE Visa', edits_allowed: true, head: {top: 'hair', height_pct: [70, 80]}, children: {under_1: {eyes_open_required: false, pose_relaxed: true}}, outputs: [print(43, 55)]},
      {slug: 'ae-emirates-id', background: {target: '#FFFFFF'}, name: 'Emirates ID / Residence Visa', edits_allowed: true, head: {top: 'hair', height_pct: [70, 80]}, children: {under_1: {eyes_open_required: false, pose_relaxed: true}}, outputs: [print(35, 45)]},
      {slug: 'in-passport', background: {target: '#FFFFFF'}, name: 'Indian Passport (applied from UAE)', edits_allowed: true, head: {top: 'hair', height_pct: [80, 85]}, children: {under_1: {eyes_open_required: false, pose_relaxed: true}}, outputs: [print(51, 51)]},
      {slug: 'us-visa', name: 'US Visa (DS-160)', edits_allowed: false, head: {top: 'hair', height_pct: [49, 68.6]}, children: {under_1: {eyes_open_required: false}}, outputs: [digital(1200, 1200)]},
      {slug: 'us-passport', name: 'US Passport', edits_allowed: false, head: {top: 'hair', height_pct: [49, 68.6]}, children: {under_1: {eyes_open_required: false}}, outputs: [print(51, 51)]},
      {slug: 'gb-passport', name: 'UK Passport', edits_allowed: false, head: {top: 'crown', height_pct: [64.4, 75.6]}, children: {under_6: {gaze_relaxed: true}, under_1: {eyes_open_required: false}}, outputs: [print(35, 45)]},
      {slug: 'eu-schengen-visa', background: {target: '#EBEBEB'}, name: 'Schengen Visa', edits_allowed: true, head: {top: 'crown', height_pct: [71.1, 80]}, children: {under_1: {eyes_open_required: false, pose_relaxed: true}}, outputs: [print(35, 45)]},
      {slug: 'ca-visitor-visa', name: 'Canada Visitor Visa (IRCC)', edits_allowed: false, head: {top: 'crown', height_pct: [68.9, 80]}, children: {under_1: {eyes_open_required: false}}, outputs: [print(35, 45)]},
      {slug: 'ca-passport', name: 'Canadian Passport', edits_allowed: false, head: {top: 'crown', height_pct: [44.3, 51.4]}, children: {under_1: {eyes_open_required: false}}, outputs: [print(50, 70)]},
    ] satisfies RuleDoc[]
  ).map((d) => [d.slug, d]),
);
