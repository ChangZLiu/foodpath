import { FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import { api, FoodSite, Invite, inviteLink, Pantry, Role, SiteLink, StaffMember } from '../api';
import { ago } from '../items';
import { Banner, prettyDate, Spinner } from '../ui';

type Filter = 'all' | 'setup' | 'behind' | 'unset';
type Row = { kind: 'pantry'; p: Pantry } | { kind: 'site'; s: FoodSite };
const PAGE = 50;
/** Open today (or hours unknown) and today's list not published yet. */
const isBehind = (p: Pantry) => !p.updated_today && p.open_today !== false;

/** Where a row is: a set-up pantry's linked FoodPath site, or the site itself (unlinked pantries have no location). */
const where = (r: Row): SiteLink | null => (r.kind === 'pantry' ? r.p.site : r.s);
const byCount = (xs: string[]) => {
  const n = new Map<string, number>();
  xs.filter(Boolean).forEach((x) => n.set(x, (n.get(x) ?? 0) + 1));
  return [...n.entries()].sort((a, b) => a[0].localeCompare(b[0]));
};

const haystack = (r: Row) => (r.kind === 'pantry'
  ? `${r.p.name} ${r.p.address} ${r.p.site?.name ?? ''} ${r.p.site?.city ?? ''} ${r.p.site?.address ?? ''}`
  : `${r.s.name} ${r.s.provider} ${r.s.city} ${r.s.address}`).toLowerCase();

/** Admins: every food pantry FoodPath knows (its 211 food sites) and every pantry set up in the CMS. Shows who has
 * not updated today; sets a site up as a CMS pantry (then invite its owner), manages people. */
export default function Admin({ onOpen }: { onOpen: (pid: string) => void }) {
  const [rows, setRows] = useState<Pantry[] | null>(null);
  const [unset, setUnset] = useState<FoodSite[]>([]);
  const [today, setToday] = useState('');
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<string | 'new' | null>(null);
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const [state, setState] = useState('');
  const [city, setCity] = useState('');
  const [zip, setZip] = useState('');
  const [shown, setShown] = useState(PAGE);
  const [busySite, setBusySite] = useState('');
  const panel = useRef<HTMLDivElement>(null);

  const load = () => api.overview().then((r) => { setRows(r.pantries); setUnset(r.sites); setToday(r.today); }).catch((e) => setError(e.message));
  useEffect(() => { load(); }, []);
  useEffect(() => { setShown(PAGE); }, [q, filter, state, city, zip]);
  useEffect(() => { if (selected) panel.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }); }, [selected]);

  const all: Row[] = useMemo(() => [
    ...(rows ?? []).map((p) => ({ kind: 'pantry' as const, p })),
    ...unset.map((s) => ({ kind: 'site' as const, s })),
  ], [rows, unset]);
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const zipq = zip.replace(/\D/g, '');
  const states = useMemo(() => byCount(all.map((r) => where(r)?.state ?? '')), [all]);
  const cities = useMemo(() => byCount(all.filter((r) => !state || where(r)?.state === state).map((r) => where(r)?.city ?? '')), [all, state]);
  const inPlace = (r: Row) => {
    const w = where(r);
    if (!state && !city && !zipq) return true;
    return !!w && (!state || w.state === state) && (!city || w.city === city) && (!zipq || w.zipcode.startsWith(zipq));
  };
  const visible = all.filter((r) =>
    (filter === 'all' || (filter === 'unset' ? r.kind === 'site' : r.kind === 'pantry' && (filter === 'setup' || isBehind(r.p))))
    && inPlace(r) && words.every((w) => haystack(r).includes(w)));
  const placeSet = !!(state || city || zipq || q);

  async function setUp(s: FoodSite) {
    setBusySite(s.site_id);
    setError('');
    try {
      const p = await api.createPantry({ name: s.name, site_id: s.site_id, address: s.address });
      await load();
      setSelected(p.pantry_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not set it up.');
    } finally {
      setBusySite('');
    }
  }

  if (!rows) return <div className="p-6">{error ? <Banner kind="warn">{error}</Banner> : <Spinner />}</div>;
  const openToday = rows.filter((p) => p.open_today !== false).length;
  const behind = rows.filter(isBehind).length;
  const current = selected && selected !== 'new' ? rows.find((p) => p.pantry_id === selected) : undefined;
  const tabs: [Filter, string, number][] = [['all', 'All', all.length], ['setup', 'Set up', rows.length],
    ['behind', 'Open today, not updated', behind], ['unset', 'Not set up yet', unset.length]];

  return (
    <div className="mx-auto max-w-5xl space-y-5 px-4 py-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Food pantries</h1>
          <p className="text-ink-muted">{prettyDate(today)}: {openToday - behind} of {openToday} pantries open today have updated ·{' '}
            {unset.length} FoodPath food sites not set up yet</p>
        </div>
        <button className="btn-ghost" onClick={() => setSelected('new')}>Add a pantry not in FoodPath</button>
      </header>
      {error && <Banner kind="warn">{error}</Banner>}

      <div ref={panel} className="scroll-mt-16 space-y-5">
        {selected === 'new' && <PantryForm onDone={(p) => { setSelected(p?.pantry_id ?? null); load(); }} />}
        {current && (
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <h2 className="text-xl font-bold">{current.name}</h2>
              <button className="btn-ghost min-h-0 px-3 py-1" onClick={() => setSelected(null)}>Close</button>
            </div>
            <Manage key={current.pantry_id} isAdmin pantry={current} onChange={load} onDeleted={() => { setSelected(null); load(); }} />
          </div>
        )}
      </div>

      <div className="card flex flex-wrap items-end gap-3">
        <div className="min-w-[12rem] flex-1">
          <label className="label" htmlFor="fq">Search</label>
          <input id="fq" className="input" placeholder="Name, provider or street" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="fstate">State</label>
          <select id="fstate" className="input w-auto" value={state} onChange={(e) => { setState(e.target.value); setCity(''); }}>
            <option value="">All states</option>
            {states.map(([s, n]) => <option key={s} value={s}>{s} ({n})</option>)}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="fcity">City</label>
          <select id="fcity" className="input w-auto max-w-[14rem]" value={city} onChange={(e) => setCity(e.target.value)}>
            <option value="">All cities</option>
            {cities.map(([c, n]) => <option key={c} value={c}>{c} ({n})</option>)}
          </select>
        </div>
        <div className="w-32">
          <label className="label" htmlFor="fzip">ZIP code</label>
          <input id="fzip" className="input" inputMode="numeric" maxLength={5} placeholder="e.g. 466" value={zip}
                 onChange={(e) => setZip(e.target.value.replace(/\D/g, '').slice(0, 5))} />
        </div>
        {placeSet && (
          <button className="btn-ghost" onClick={() => { setQ(''); setState(''); setCity(''); setZip(''); }}>Clear</button>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm text-ink-muted">{visible.length} shown</span>
        <div className="flex flex-wrap gap-1" role="tablist">
          {tabs.map(([k, label, n]) => (
            <button key={k} role="tab" aria-selected={filter === k} onClick={() => setFilter(k)}
                    className={`chip cursor-pointer ${filter === k ? 'bg-primary text-white' : 'bg-neutral-soft'}`}>{label} ({n})</button>
          ))}
        </div>
      </div>

      <div className="card overflow-x-auto p-0">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-border bg-neutral-soft text-ink-muted">
            <tr><th className="p-3">Pantry</th><th className="p-3">Location</th><th className="p-3">Status</th><th className="p-3">People</th><th className="p-3" /></tr>
          </thead>
          <tbody className="divide-y divide-border">
            {visible.length === 0 && <tr><td colSpan={5} className="p-4 text-ink-muted">Nothing matches.</td></tr>}
            {visible.slice(0, shown).map((r) => r.kind === 'pantry' ? (
              <tr key={r.p.pantry_id} className={selected === r.p.pantry_id ? 'bg-primary-soft/40' : ''}>
                <td className="p-3"><div className="font-semibold">{r.p.name}</div>
                  <div className="text-ink-muted">{r.p.site?.address || r.p.address}{!r.p.site && <span className="chip ml-1 bg-warn-soft text-warn">not linked to FoodPath</span>}</div></td>
                <td className="p-3">{r.p.site ? `${r.p.site.city}${r.p.site.state ? `, ${r.p.site.state}` : ''} ${r.p.site.zipcode}` : ''}</td>
                <td className="p-3">
                  {r.p.updated_today ? <span className="chip bg-primary-soft text-primary">updated today</span>
                    : r.p.open_today === false ? <span className="chip bg-neutral-soft">closed today</span>
                    : r.p.last_list_date ? <span className="chip bg-warn-soft text-warn">last {prettyDate(r.p.last_list_date)}</span>
                    : <span className="chip bg-neutral-soft">no list yet</span>}
                  {r.p.last_updated_at && <div className="mt-1 text-ink-muted">{ago(r.p.last_updated_at)}</div>}
                </td>
                <td className="p-3">{r.p.staff ?? 0}</td>
                <td className="whitespace-nowrap p-3 text-right">
                  <button className="btn-ghost min-h-0 px-3 py-1" onClick={() => setSelected(selected === r.p.pantry_id ? null : r.p.pantry_id)}>Manage</button>{' '}
                  <button className="btn-ghost min-h-0 px-3 py-1" onClick={() => onOpen(r.p.pantry_id)}>Edit list</button>
                </td>
              </tr>
            ) : (
              <tr key={r.s.site_id}>
                <td className="p-3"><div className="font-semibold">{r.s.name}{r.s.provider ? ` · ${r.s.provider}` : ''}</div>
                  <div className="text-ink-muted">{r.s.address}{r.s.phone ? ` · ${r.s.phone}` : ''}</div></td>
                <td className="p-3">{r.s.city}{r.s.state ? `, ${r.s.state}` : ''} {r.s.zipcode}</td>
                <td className="p-3"><span className="chip bg-neutral-soft">not set up</span></td>
                <td className="p-3 text-ink-muted">–</td>
                <td className="whitespace-nowrap p-3 text-right">
                  <button className="btn-primary min-h-0 px-3 py-1" disabled={busySite === r.s.site_id} onClick={() => setUp(r.s)}>
                    {busySite === r.s.site_id ? 'Setting up…' : 'Set up'}</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {visible.length > shown && (
        <div className="text-center">
          <button className="btn-ghost" onClick={() => setShown((n) => n + PAGE)}>Show more ({visible.length - shown} left)</button>
        </div>
      )}
    </div>
  );
}

function SitePicker({ value, onPick }: { value: SiteLink | null; onPick: (s: SiteLink | null) => void }) {
  const [q, setQ] = useState('');
  const [found, setFound] = useState<SiteLink[]>([]);
  useEffect(() => {
    if (q.trim().length < 2) { setFound([]); return; }
    const t = setTimeout(() => api.sites(q).then((r) => setFound(r.sites)).catch(() => setFound([])), 250);
    return () => clearTimeout(t);
  }, [q]);
  return (
    <div>
      <span className="label">FoodPath site (how visitors find this pantry)</span>
      {value ? (
        <div className="flex items-center justify-between rounded-btn border border-border p-2">
          <span>{value.name}<span className="text-ink-muted">{value.address ? ` · ${value.address}` : ''}{value.city ? `, ${value.city}` : ''}</span></span>
          <button type="button" className="text-sm font-semibold text-primary underline" onClick={() => onPick(null)}>Change</button>
        </div>
      ) : (
        <>
          <input className="input" placeholder="Search by name, city or ZIP" value={q} onChange={(e) => setQ(e.target.value)} />
          {found.length > 0 && (
            <ul className="mt-1 max-h-56 divide-y divide-border overflow-auto rounded-btn border border-border">
              {found.map((s) => (
                <li key={s.site_id}><button type="button" className="w-full p-2 text-left hover:bg-neutral-soft" onClick={() => { onPick(s); setQ(''); }}>
                  <b>{s.name}</b> <span className="text-sm text-ink-muted">{s.address}{s.city ? `, ${s.city}` : ''}</span>
                </button></li>
              ))}
            </ul>
          )}
          <p className="mt-1 text-sm text-ink-muted">Optional, but until it is linked FoodPath cannot use this pantry's list.</p>
        </>
      )}
    </div>
  );
}

function PantryForm({ pantry, onDone, isAdmin = true }: { pantry?: Pantry; onDone: (p: Pantry | null) => void; isAdmin?: boolean }) {
  const [name, setName] = useState(pantry?.name ?? '');
  const [address, setAddress] = useState(pantry?.address ?? '');
  const [site, setSite] = useState<SiteLink | null>(pantry?.site ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    const body = { name, address, site_id: site?.site_id ?? '' };
    try {
      onDone(pantry ? await api.updatePantry(pantry.pantry_id, body) : await api.createPantry(body));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="card space-y-3">
      <h2 className="text-lg font-semibold">{pantry ? 'Pantry details' : 'New pantry'}</h2>
      {error && <Banner kind="warn">{error}</Banner>}
      <div><label className="label" htmlFor="pn">Name</label>
        <input id="pn" className="input" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></div>
      <div><label className="label" htmlFor="pa">Address (optional)</label>
        <input id="pa" className="input" maxLength={200} value={address} onChange={(e) => setAddress(e.target.value)} /></div>
      {isAdmin ? <SitePicker value={site} onPick={(s) => { setSite(s); if (s && !name) setName(s.name); }} /> : (
        <p className="text-sm text-ink-muted">
          {site ? <>FoodPath lists this pantry as <b>{site.name}</b>.</> : 'Not linked to a FoodPath site yet.'} A FoodPath administrator manages this link.
        </p>
      )}
      <div className="flex gap-2">
        <button className="btn-primary" disabled={busy || !name.trim()}>{busy ? 'Saving…' : 'Save'}</button>
        {!pantry && <button type="button" className="btn-ghost" onClick={() => onDone(null)}>Cancel</button>}
      </div>
    </form>
  );
}

const ROLE_LABEL: Record<Role, string> = { owner: 'Owner', staff: 'Staff' };

/** People who can edit a pantry, and invite links. Admins see it under All pantries; owners under People. */
export function Manage({ pantry, isAdmin, onChange, onDeleted }: { pantry: Pantry; isAdmin: boolean; onChange: () => void; onDeleted: () => void }) {
  const [staff, setStaff] = useState<StaffMember[] | null>(null);
  const [msg, setMsg] = useState<{ kind: 'ok' | 'warn'; text: string } | null>(null);

  const load = () => api.staff(pantry.pantry_id).then((r) => setStaff(r.staff)).catch((e) => setMsg({ kind: 'warn', text: e.message }));
  useEffect(() => { load(); }, [pantry.pantry_id]);

  async function del() {
    if (!confirm(`Delete ${pantry.name}, its staff access and every list it has published? This cannot be undone.`)) return;
    try { await api.deletePantry(pantry.pantry_id); onDeleted(); } catch (e) { setMsg({ kind: 'warn', text: e instanceof Error ? e.message : 'Could not delete.' }); }
  }

  return (
    <div className={isAdmin ? 'grid gap-5 md:grid-cols-2' : 'mx-auto grid max-w-5xl gap-5 px-4 py-5 md:grid-cols-2'}>
      <div className="space-y-5">
        <PantryForm pantry={pantry} isAdmin={isAdmin} onDone={() => { setMsg({ kind: 'ok', text: 'Saved.' }); onChange(); }} />
        <Invites pantry={pantry} />
      </div>
      <section className="card space-y-3 self-start">
        <h2 className="text-lg font-semibold">People who can edit</h2>
        {msg && <Banner kind={msg.kind}>{msg.text}</Banner>}
        {!staff ? <Spinner /> : staff.length === 0 ? <p className="text-ink-muted">Nobody yet. Send the pantry's owner an invite link.</p> : (
          <ul className="divide-y divide-border">
            {staff.map((m) => (
              <li key={m.user_id} className="flex items-center justify-between gap-2 py-2">
                <span className="min-w-0 truncate">{m.email || m.user_id}</span>
                <span className="flex items-center gap-2">
                  <span className={`chip ${m.role === 'owner' ? 'bg-primary-soft text-primary' : 'bg-neutral-soft'}`}>{ROLE_LABEL[m.role ?? 'staff']}</span>
                  {(isAdmin || m.role !== 'owner') && (
                    <button className="btn-ghost min-h-0 px-3 py-1 text-sm" onClick={async () => {
                      if (!confirm(`Remove ${m.email || 'this person'}'s access to ${pantry.name}?`)) return;
                      await api.removeStaff(pantry.pantry_id, m.user_id).catch((e) => setMsg({ kind: 'warn', text: e.message }));
                      load();
                      onChange();
                    }}>Remove</button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
        <p className="text-sm text-ink-muted">To give someone access, send them an invite link. Owners can also invite people;
          staff only edit the food list.</p>
        {isAdmin && <><hr className="border-border" /><button className="btn-danger" onClick={del}>Delete pantry</button></>}
      </section>
    </div>
  );
}

function Invites({ pantry }: { pantry: Pantry }) {
  const [open, setOpen] = useState<Invite[] | null>(null);
  const [role, setRole] = useState<Role>('owner');
  const [email, setEmail] = useState('');
  const [fresh, setFresh] = useState<{ link: string; invite: Invite } | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);

  const load = () => api.invites(pantry.pantry_id).then((r) => setOpen(r.invites)).catch((e) => setError(e.message));
  useEffect(() => { load(); }, [pantry.pantry_id]);

  async function create(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    setCopied(false);
    try {
      const r = await api.createInvite(pantry.pantry_id, { role, email: email.trim() });
      setFresh({ link: inviteLink(r.token), invite: r });
      setEmail('');
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create the link.');
    } finally {
      setBusy(false);
    }
  }

  async function copy(text: string) {
    try { await navigator.clipboard.writeText(text); setCopied(true); } catch { setCopied(false); }
  }

  const mail = (f: { link: string; invite: Invite }) => {
    const subject = `Your FoodPath account for ${pantry.name}`;
    const body = `Hello,\n\nUse this link to create your FoodPath pantry inventory account for ${pantry.name}, so you can update the food you have each day:\n\n${f.link}\n\nThe account is for this email address (${f.invite.email}). The link works once.`;
    return `mailto:${encodeURIComponent(f.invite.email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
  };

  return (
    <section className="card space-y-3">
      <h2 className="text-lg font-semibold">Invite links</h2>
      <p className="text-sm text-ink-muted">An invite link is the only way to get an account. The person opens it, sees {pantry.name} and
        the email you enter here, and chooses a password. Each link works once, until you cancel it.</p>
      {error && <Banner kind="warn">{error}</Banner>}
      <form onSubmit={create} className="space-y-2">
        <div className="flex flex-wrap gap-2">
          <select className="input w-auto" aria-label="Invite as" value={role} onChange={(e) => setRole(e.target.value as Role)}>
            <option value="owner">Owner</option><option value="staff">Staff</option>
          </select>
          <input className="input min-w-0 flex-1" type="email" required placeholder="Their email" value={email}
                 onChange={(e) => setEmail(e.target.value)} aria-label="Their email" />
          <button className="btn-primary" disabled={busy}>{busy ? 'Creating…' : 'Create link'}</button>
        </div>
      </form>
      {fresh && (
        <div className="space-y-2 rounded-btn border border-primary bg-primary-soft/40 p-3">
          <p className="text-sm font-semibold">New {ROLE_LABEL[fresh.invite.role].toLowerCase()} link for {fresh.invite.email}. Copy it now: it is not shown again.</p>
          <input className="input font-mono text-sm" readOnly value={fresh.link} onFocus={(e) => e.target.select()} aria-label="Invite link" />
          <div className="flex flex-wrap gap-2">
            <button type="button" className="btn-primary min-h-0 py-1.5" onClick={() => copy(fresh.link)}>{copied ? 'Copied' : 'Copy link'}</button>
            <a className="btn-ghost min-h-0 py-1.5" href={mail(fresh)}>Write an email</a>
          </div>
        </div>
      )}
      {open && open.length > 0 && (
        <ul className="divide-y divide-border text-sm">
          {open.map((i) => (
            <li key={i.invite_id} className="flex items-center justify-between gap-2 py-2">
              <span>{ROLE_LABEL[i.role]} · {i.email} · sent {new Date(i.created_at).toLocaleDateString()}</span>
              <button className="btn-ghost min-h-0 px-3 py-1 text-sm" onClick={async () => {
                await api.cancelInvite(pantry.pantry_id, i.invite_id).catch((e) => setError(e.message));
                if (fresh?.invite.invite_id === i.invite_id) setFresh(null);
                load();
              }}>Cancel</button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
