/**
 * /admin: the gate (admins only; everyone else goes to the login page) and the frame
 * (header + section nav). The section comes from the URL hash (hash.ts).
 */
import {useEffect} from 'react';
import {api} from '../api/client';
import {useMe} from '../api/useMe';
import {brand} from '../content';
import {Loading} from '../ui/kit';
import {toLogin} from './api';
import {AuditPage} from './AuditPage';
import {Dashboard} from './Dashboard';
import {useHash} from './hash';
import {OrderDetailPage} from './OrderDetail';
import {OrdersPage} from './OrdersPage';
import {ReviewQueue} from './ReviewQueue';
import {RuleEditor, RulesPage} from './RulesPage';
import {SettingsPage} from './SettingsPage';

const NAV = [
  ['', 'Dashboard'],
  ['review', 'Review'],
  ['orders', 'Orders'],
  ['rules', 'Rules'],
  ['settings', 'Settings'],
  ['audit', 'Audit log'],
] as const;

export function AdminApp() {
  const [me] = useMe();
  const route = useHash();
  const isAdmin = me !== 'loading' && me?.role === 'admin';

  useEffect(() => {
    if (me !== 'loading' && !isAdmin) toLogin(); // not logged in, a guest, or a customer
  }, [me, isAdmin]);

  if (!isAdmin) return <div className="min-h-svh bg-canvas"><Loading text={me === 'loading' ? 'Loading…' : 'Going to the login page…'} /></div>;

  const [section = '', id] = route.parts;
  let page;
  if (section === 'review') page = <ReviewQueue />;
  else if (section === 'orders' && id) page = <OrderDetailPage key={id} id={id} />;
  else if (section === 'orders') page = <OrdersPage params={route.params} />;
  else if (section === 'rules' && id) page = <RuleEditor key={id} slug={id} />;
  else if (section === 'rules') page = <RulesPage />;
  else if (section === 'settings') page = <SettingsPage />;
  else if (section === 'audit') page = <AuditPage params={route.params} />;
  else page = <Dashboard />;

  async function logout() {
    await api('/api/auth/logout', {method: 'POST'}).catch(() => undefined);
    location.href = '/';
  }

  return (
    <div className="min-h-svh bg-canvas text-ink">
      <header className="sticky top-0 z-30 border-b border-ink/8 bg-canvas/95 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-[1240px] items-center justify-between gap-4 px-5 md:px-8">
          <a href="#/" className="flex items-baseline gap-2">
            <span className="display text-[22px] tracking-[0.06em]">{brand.name}</span>
            <span className="label rounded-full bg-ink px-2 py-0.5 text-bone">Admin</span>
          </a>
          <div className="flex items-center gap-3 text-[13.5px]">
            <span className="hidden text-ink/55 sm:inline">{me.email}</span>
            <button type="button" onClick={logout} className="inline-flex min-h-10 items-center rounded-full px-3 font-medium text-ink/65 hover:text-ink">
              Log out
            </button>
          </div>
        </div>
        {/* Section tabs: scroll sideways on a tablet instead of wrapping. */}
        <nav aria-label="Admin sections" className="mx-auto flex max-w-[1240px] gap-1 overflow-x-auto px-3 pb-2 md:px-6">
          {NAV.map(([path, label]) => {
            const active = section === path;
            return (
              <a
                key={path}
                href={`#/${path}`}
                aria-current={active ? 'page' : undefined}
                className={`inline-flex min-h-10 shrink-0 items-center rounded-full px-4 text-[14px] font-semibold ${active ? 'bg-ink text-bone' : 'text-ink/65 hover:bg-ink/5 hover:text-ink'}`}
              >
                {label}
              </a>
            );
          })}
        </nav>
      </header>
      <main className="mx-auto max-w-[1240px] px-4 pt-6 pb-16 sm:px-5 md:px-8">{page}</main>
    </div>
  );
}
