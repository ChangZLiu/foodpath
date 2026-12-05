import { useEffect, useState } from 'react';
import { api, ApiError, Category, Me } from './api';
import { clearSession, SIGN_IN_URL, signOut, toSignIn, token } from './auth';
import Admin, { Manage } from './pages/Admin';
import Editor from './pages/Editor';
import Join from './pages/Join';
import Login from './pages/Login';
import { Banner, Spinner } from './ui';

/** Routes are hash-based (#/p/<pantry id>, #/p/<id>/people, #/admin, #/invite/<token>) so the static host needs no
 * rewrites beyond /cms/index.html. */
type Route = { kind: 'home' } | { kind: 'pantry'; pid: string } | { kind: 'people'; pid: string } | { kind: 'admin' }
  | { kind: 'invite'; token: string };

function parse(hash: string): Route {
  const m = hash.match(/^#\/p\/(p_[0-9a-f]{16})(\/people)?$/);
  if (m) return m[2] ? { kind: 'people', pid: m[1] } : { kind: 'pantry', pid: m[1] };
  const inv = hash.match(/^#\/invite\/([A-Za-z0-9_-]{32})$/);
  if (inv) return { kind: 'invite', token: inv[1] };
  if (hash === '#/admin') return { kind: 'admin' };
  return { kind: 'home' };
}

export default function App() {
  const [signedIn, setSignedIn] = useState(!!token());
  const [me, setMe] = useState<Me | null>(null);
  const [cats, setCats] = useState<Category[]>([]);
  const [error, setError] = useState('');
  const [route, setRoute] = useState<Route>(parse(window.location.hash));
  const [reload, setReload] = useState(0);
  const [refused, setRefused] = useState('');

  useEffect(() => {
    const on = () => setRoute(parse(window.location.hash));
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);

  useEffect(() => {
    if (!signedIn || route.kind === 'invite') return;     // the invite page needs no account yet
    Promise.all([api.me(), api.categories()])
      .then(([m, c]) => { setMe(m); setCats(c.categories); })
      .catch((e) => {
        // a saved session for an account that has no CMS access (or just lost it): back to sign-in with the reason
        if (e instanceof ApiError && e.status === 403) { clearSession(); setMe(null); setRefused(e.message); setSignedIn(false); }
        else setError(e.message);
      });
  }, [signedIn, reload, route.kind === 'invite']);

  const go = (hash: string) => { window.location.hash = hash; };
  if (route.kind === 'invite') {
    return <Join token={route.token} signedIn={signedIn}
                 onJoined={(pid) => { setSignedIn(true); setReload((n) => n + 1); go(`#/p/${pid}`); }} />;
  }
  if (!signedIn && SIGN_IN_URL) { toSignIn(refused); return <div className="p-6"><Spinner /></div>; }   // the app's shared page
  if (!signedIn) return <Login key={refused} notice={refused} onDone={() => { setRefused(''); setSignedIn(true); }} />;
  if (error) return <div className="mx-auto max-w-xl p-6"><Banner kind="warn">{error}</Banner></div>;
  if (!me) return <div className="p-6"><Spinner /></div>;

  let view = route;
  const managed = (pid: string) => me.pantries.find((p) => p.pantry_id === pid && (p.role === 'owner' || p.role === 'admin'));
  const canManage = (pid: string) => !!managed(pid);
  // staff with exactly one pantry land straight on its list; admins land on the overview
  if (view.kind === 'home') {
    if (me.is_admin) view = { kind: 'admin' };
    else if (me.pantries.length === 1) view = { kind: 'pantry', pid: me.pantries[0].pantry_id };
  }

  return (
    <div className="min-h-screen">
      <nav className="sticky top-0 z-10 border-b border-border bg-surface">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-2 px-4 py-2">
          <a href="#/" className="mr-auto font-bold text-primary">FoodPath · Pantry inventory</a>
          {(view.kind === 'pantry' || view.kind === 'people') && canManage(view.pid) && (
            view.kind === 'pantry'
              ? <button className="btn-ghost min-h-0 py-1.5" onClick={() => go(`#/p/${view.pid}/people`)}>People</button>
              : <button className="btn-ghost min-h-0 py-1.5" onClick={() => go(`#/p/${view.pid}`)}>Food list</button>
          )}
          {me.is_admin && <button className="btn-ghost min-h-0 py-1.5" onClick={() => go('#/admin')}>All pantries</button>}
          {!me.is_admin && me.pantries.length > 1 && (
            <select className="input min-h-0 w-auto py-1.5" aria-label="Pantry" value={view.kind === 'pantry' || view.kind === 'people' ? view.pid : ''}
                    onChange={(e) => go(`#/p/${e.target.value}`)}>
              <option value="" disabled>Choose a pantry</option>
              {me.pantries.map((p) => <option key={p.pantry_id} value={p.pantry_id}>{p.name}</option>)}
            </select>
          )}
          <button className="btn-ghost min-h-0 py-1.5" onClick={signOut}>Sign out</button>
        </div>
      </nav>

      {view.kind === 'admin' && me.is_admin && <Admin onOpen={(pid) => go(`#/p/${pid}`)} />}
      {view.kind === 'people' && (managed(view.pid)
        ? <Manage key={view.pid} pantry={managed(view.pid)!} isAdmin={me.is_admin} onChange={() => setReload((n) => n + 1)}
                  onDeleted={() => { setReload((n) => n + 1); go('#/admin'); }} />
        : <div className="p-6"><Banner kind="warn">Only the pantry's owner can manage its people.</Banner></div>)}
      {view.kind === 'pantry' && <Editor key={view.pid} pantryId={view.pid} today={me.today} categories={cats} />}
      {view.kind === 'home' && (
        <div className="mx-auto max-w-xl space-y-4 p-6">
          {me.pantries.length === 0 ? (
            <Banner>Your account is not linked to a pantry yet. Ask your FoodPath administrator to add you.</Banner>
          ) : (
            <>
              <h1 className="text-2xl font-bold">Choose a pantry</h1>
              <ul className="space-y-2">
                {me.pantries.map((p) => (
                  <li key={p.pantry_id}>
                    <a className="card flex items-center justify-between hover:border-primary" href={`#/p/${p.pantry_id}`}>
                      <span className="font-semibold">{p.name}</span>
                      {p.updated_today ? <span className="chip bg-primary-soft text-primary">updated today</span> : <span className="chip bg-warn-soft text-warn">needs today's list</span>}
                    </a>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
      {view.kind === 'admin' && !me.is_admin && <div className="p-6"><Banner kind="warn">Admins only.</Banner></div>}
    </div>
  );
}
