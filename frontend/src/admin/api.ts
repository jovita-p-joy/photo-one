/**
 * Admin calls: the shared api() plus two admin rules.
 *  - A 401/403 means the session ended or is not an admin's: go to the login page and come
 *    back to the same admin section afterwards.
 *  - 422 field errors ([{loc, msg}]) are kept whole, so forms can list every problem.
 */
import {api, ApiError} from '../api/client';

export function toLogin(): void {
  location.replace(`/login?next=${encodeURIComponent('/admin' + location.hash)}`);
}

type Opts = {method?: string; body?: unknown; signal?: AbortSignal};

export async function adminApi<T>(path: string, opts: Opts = {}): Promise<T> {
  try {
    return await api<T>(path, opts);
  } catch (e) {
    if (e instanceof ApiError && (e.status === 401 || e.status === 403)) toLogin();
    throw e;
  }
}

/** Every field problem of a 422 as "path: message" lines; the error message otherwise. */
export function fieldErrors(e: unknown): string[] {
  if (e instanceof ApiError && Array.isArray(e.detail)) {
    return e.detail.map((d: {loc?: unknown[]; msg?: string}) => {
      const where = (d.loc ?? []).filter((p) => p !== 'body').join('.');
      const msg = String(d.msg ?? '').replace(/^Value error, /, '');
      return where ? `${where}: ${msg}` : msg;
    });
  }
  return [e instanceof Error ? e.message : String(e)];
}

/** Minutes east of UTC, for the API's "today" and date filters (Dubai = 240). */
export const tzOffset = () => -new Date().getTimezoneOffset();

export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
}
