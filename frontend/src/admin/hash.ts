/**
 * The admin is one page; the part after # says which section is open:
 *   #/  #/review  #/orders?status=paid  #/orders/<id>  #/rules  #/rules/<slug>  #/settings  #/audit
 * Not a router library: ~20 lines over the browser's own hashchange event, so links,
 * reloads and the back button all work.
 */
import {useEffect, useState} from 'react';

export type Route = {parts: string[]; params: URLSearchParams};

export function parseHash(hash: string): Route {
  const [path, query = ''] = hash.replace(/^#\/?/, '').split('?');
  return {parts: path.split('/').filter(Boolean).map(decodeURIComponent), params: new URLSearchParams(query)};
}

export function useHash(): Route {
  const [route, setRoute] = useState(() => parseHash(location.hash));
  useEffect(() => {
    const on = () => setRoute(parseHash(location.hash));
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  return route;
}

/** "#/orders?status=paid" from a path and params (empty values left out). */
export function href(path: string, params: Record<string, string | undefined> = {}): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) p.set(k, v);
  const q = p.toString();
  return `#/${path}${q ? `?${q}` : ''}`;
}

/** Change the URL without adding a history entry (filters typed into a box). */
export function replaceHash(to: string): void {
  history.replaceState(null, '', to);
  window.dispatchEvent(new HashChangeEvent('hashchange'));
}
