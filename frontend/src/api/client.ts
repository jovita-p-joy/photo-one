/**
 * The one way pages talk to the API. Every call goes to /api/... on the page's own origin
 * (the Vite proxy in development, the same domain in production), so the session cookie
 * set by the API is sent automatically.
 *
 * Every failure becomes an ApiError whose `message` can be shown to the customer as-is.
 */
import {DEMO} from '../demo/mode';
import {MSG} from './messages';

export type ErrorKind =
  | 'offline' // the request never got an answer: no network / server down
  | 'server' // the server answered with a crash (5xx, or the dev proxy's empty 500)
  | 'http'; // a normal 4xx answer with the API's own message

export class ApiError extends Error {
  constructor(
    readonly kind: ErrorKind,
    message: string,
    readonly status = 0,
    /** Machine code when the API sends {code, message} (e.g. "too_many_points"). */
    readonly code: string | null = null,
    /** The full `detail` the API sent, for callers that need extra fields (max_points, messages). */
    readonly detail: unknown = null,
  ) {
    super(message);
  }
}

type Opts = {method?: string; body?: unknown; signal?: AbortSignal};

export async function api<T>(path: string, {method = 'GET', body, signal}: Opts = {}): Promise<T> {
  // Demo build: there is no server. Callers already treat "offline" gracefully (anonymous
  // visitor, built-in country list, advertised price), so no request is made at all.
  if (DEMO) throw new ApiError('offline', 'Available in the full version.');
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      signal,
      credentials: 'same-origin',
      headers: body === undefined ? undefined : {'Content-Type': 'application/json'},
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new ApiError('offline', navigator.onLine === false ? MSG.noInternet : MSG.serverDown);
  }
  return parse<T>(res.status, res.headers.get('content-type'), await res.text());
}

/** Shared by fetch and the XHR upload: status + body text -> data, or an ApiError. */
export function parse<T>(status: number, contentType: string | null, text: string): T {
  const json = contentType?.includes('json') ? safeJson(text) : undefined;
  if (status >= 200 && status < 300) return (status === 204 ? undefined : json) as T;
  // No JSON on an error = it did not come from our API's handlers: the dev proxy says 500 with
  // an empty body when FastAPI is not running; nginx says 502/504. Both mean "server down".
  if (json === undefined || status >= 500) {
    if (json === undefined && (status === 500 || status === 502 || status === 503 || status === 504))
      throw new ApiError('offline', MSG.serverDown, status);
    throw new ApiError('server', MSG.serverError, status);
  }
  const detail = (json as {detail?: unknown} | null)?.detail;
  throw new ApiError('http', messageFor(status, detail), status, codeOf(detail), detail);
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

function codeOf(detail: unknown): string | null {
  return detail && typeof detail === 'object' && 'code' in detail ? String((detail as {code: unknown}).code) : null;
}

/** The API's own messages are already written for customers; fall back to ours by status. */
function messageFor(status: number, detail: unknown): string {
  if (typeof detail === 'string' && detail) return detail;
  if (detail && typeof detail === 'object' && 'message' in detail) return String((detail as {message: unknown}).message);
  // FastAPI's field validation: [{loc, msg}] -> the first message ("Value error, Enter a valid email address.")
  if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg).replace(/^Value error, /, '');
  return MSG.byStatus[status] ?? MSG.serverError;
}

/** Message for anything a page catches (ApiError or not). */
export function errorText(e: unknown): string {
  return e instanceof ApiError ? e.message : MSG.serverError;
}
