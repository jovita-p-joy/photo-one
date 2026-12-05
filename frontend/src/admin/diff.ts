/**
 * What changed between two JSON values, as a flat list of paths:
 *   {head: {height_pct: [50, 69]}} vs {head: {height_pct: [50, 70]}}  ->  head.height_pct.1: 69 -> 70
 * Used by the rule history and the audit log. Small on purpose (no diff library).
 */
export type Change = {path: string; kind: 'added' | 'removed' | 'changed'; before?: unknown; after?: unknown};

function flatten(value: unknown, prefix: string, out: Map<string, unknown>): void {
  if (value !== null && typeof value === 'object') {
    const entries = Array.isArray(value) ? value.map((v, i) => [String(i), v] as const) : Object.entries(value);
    if (entries.length === 0) out.set(prefix, value); // keep {} and [] visible
    for (const [k, v] of entries) flatten(v, prefix ? `${prefix}.${k}` : k, out);
  } else {
    out.set(prefix, value);
  }
}

export function diff(before: unknown, after: unknown): Change[] {
  const a = new Map<string, unknown>();
  const b = new Map<string, unknown>();
  flatten(before, '', a);
  flatten(after, '', b);
  const changes: Change[] = [];
  for (const [path, v] of a) {
    if (!b.has(path)) changes.push({path, kind: 'removed', before: v});
    else if (JSON.stringify(b.get(path)) !== JSON.stringify(v)) changes.push({path, kind: 'changed', before: v, after: b.get(path)});
  }
  for (const [path, v] of b) if (!a.has(path)) changes.push({path, kind: 'added', after: v});
  return changes.sort((x, y) => x.path.localeCompare(y.path, undefined, {numeric: true}));
}

/** A value for display: strings unquoted, everything else as compact JSON. */
export function show(v: unknown): string {
  if (v === undefined) return '—';
  if (typeof v === 'string') return v;
  return JSON.stringify(v);
}
