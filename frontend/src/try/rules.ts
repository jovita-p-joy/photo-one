/**
 * The demo's documents: the seed rule files themselves (backend/engine/rules/*.json), bundled
 * at build time, so there is no copy to keep in step. Each document gets the studio block the
 * API adds in demo studio mode (app/routers/rules.py studio_framing), so the reused camera
 * guide frames a studio portrait exactly as it does against the server.
 */
import {toGuide, type GuideRules, type RuleDoc} from '../camera/rules';
import type {Subject} from '../flow/selection';
import {TRY} from './config';

type RuleFile = {country_code: string; country_name: string; documents: (RuleDoc & {doc_type?: string})[]};

// Vite reads these at build time; nothing is fetched at runtime.
const files = import.meta.glob<RuleFile>('../../../backend/engine/rules/*.json', {eager: true, import: 'default'});

export type DemoDoc = {slug: string; name: string; type: string; raw: RuleDoc};
export type DemoCountry = {code: string; name: string; docs: DemoDoc[]};

export const DEMO_COUNTRIES: DemoCountry[] = Object.values(files)
  .map((f) => ({
    code: f.country_code,
    name: f.country_name,
    docs: f.documents.map((d) => ({slug: d.slug, name: d.name, type: d.doc_type ?? '', raw: d})),
  }))
  .sort((a, b) => (a.code === 'AE' ? -1 : b.code === 'AE' ? 1 : a.name.localeCompare(b.name))); // UAE first (the client's market)

const S = TRY.studio;

/** The camera guide's rules for a document, in studio framing (like the API with DEMO_STUDIO). */
export function demoGuide(doc: DemoDoc, subject: Subject = 'adult'): GuideRules {
  return toGuide(
    {
      ...doc.raw,
      studio: {
        head_pct: [S.headPct, S.headPct],
        head_pct_max: S.headPct,
        top_margin_pct: S.topMarginPct,
        background: S.background,
        aspect: S.aspect,
        camera_head_pct: S.cameraHeadPct,
        closer_below_pct: S.closerBelowPct,
        back_above_pct: S.backAbovePct,
        room_head_pct: S.roomHeadPct,
      },
    },
    subject,
    'bundled',
  );
}
