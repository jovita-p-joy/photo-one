/**
 * The order being worked on, handed from page to page like the selection (flow/selection.ts):
 * ?order=<id> in the URL first, sessionStorage second (a page opened without the query, e.g. "Back").
 */
import type {BackendSubject} from '../api/types';
import type {Subject} from './selection';

const KEY = 'photoone.order';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function saveOrderId(id: string): void {
  try {
    sessionStorage.setItem(KEY, id);
  } catch {
    // storage disabled: the URL still carries it
  }
}

export function readOrderId(): string | null {
  let id = new URLSearchParams(location.search).get('order');
  if (!id) {
    try {
      id = sessionStorage.getItem(KEY);
    } catch {
      id = null;
    }
  }
  return id && UUID.test(id) ? id : null;
}

/** /orders/{id}: the id from the path (the link in the emails). */
export function orderIdFromPath(): string | null {
  const id = location.pathname.match(/^\/orders\/([^/]+)/)?.[1] ?? new URLSearchParams(location.search).get('id');
  return id && UUID.test(id) ? id : null;
}

/** The start page says "baby"; the API says "infant". */
export const toBackendSubject = (s: Subject): BackendSubject => (s === 'baby' ? 'infant' : s);
