import {useEffect, useState} from 'react';
import {api} from './client';
import type {User} from './types';

/**
 * Who is using the site: a registered user, a guest (has a guest session from an earlier
 * order on this browser), or nobody. 'loading' until known; if the server can't be reached
 * we treat the visitor as anonymous (the page shows its own error on the next real call).
 */
export type Me = User | null | 'loading';

export function useMe(): [Me, (u: User | null) => void] {
  const [me, setMe] = useState<Me>('loading');
  useEffect(() => {
    let alive = true;
    api<User>('/api/auth/me')
      .then((u) => alive && setMe(u))
      .catch(() => alive && setMe(null)); // 401 = not logged in; offline = treat as anonymous
    return () => {
      alive = false;
    };
  }, []);
  return [me, setMe];
}

export const isRegistered = (me: Me): me is User => !!me && me !== 'loading' && !me.is_guest;
