/** The first step in live mode: where the person starts. The phone's location, or a typed address checked on the server
 *  (POST /api/location, no AI), confirmed before it is used. Search and directions both start from it. */
import { FormEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError } from '../api/client';
import { mapSearchUrl, resolvePhone, resolveTyped, StartPoint } from '../api/start';
import { getPosition } from '../platform';
import { CheckIcon, ExternalIcon, HomeIcon, MapIcon, PencilIcon } from './icons';

const primaryBtn = 'flex min-h-tap w-full items-center justify-center gap-2 rounded-btn bg-primary px-4 font-bold text-white disabled:opacity-60';
const secondaryBtn = 'flex min-h-tap w-full items-center justify-center gap-2 rounded-btn border border-border-strong bg-surface px-4 font-bold text-primary disabled:opacity-60';

/** The home area saved on the account (Account > Home area, kept only with that consent): a ZIP code, town or county. */
export interface SavedHome { zipcode?: string; city?: string; county?: string }

/** What to look up for the saved home area (the most exact part first) and how to name it; undefined when nothing is saved. */
export function homeQuery(h?: SavedHome | null): { text: string; name: string } | undefined {
  if (!h) return undefined;
  const zip = h.zipcode?.trim(), city = h.city?.trim(), county = h.county?.trim();
  if (zip) return { text: zip, name: city ? `${city} ${zip}` : zip };
  if (city) return { text: `${city}, IN`, name: city };
  if (county) return { text: `${county} County, IN`, name: `${county} County` };
  return undefined;
}

export function StartPointCard({ onSet, onCancel, home }: { onSet: (s: StartPoint) => void; onCancel?: () => void; home?: SavedHome | null }) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<'choose' | 'type' | 'confirm'>('choose');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState<'gps' | 'find' | 'home'>();
  const saved = homeQuery(home);
  const [error, setError] = useState<string>();
  const [found, setFound] = useState<StartPoint>();

  const failure = (e: unknown) => (e instanceof ApiError && e.message ? e.message : t('start.failed'));

  const useDevice = async () => {
    setBusy('gps'); setError(undefined);
    let pos: GeolocationPosition;
    try {
      pos = await getPosition({ enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
    } catch (e) {
      setBusy(undefined); setMode('type');
      setError(t((e as GeolocationPositionError)?.code === 1 ? 'start.denied' : 'start.noFix'));
      return;
    }
    try {
      onSet(await resolvePhone(pos.coords.latitude, pos.coords.longitude));
    } catch (e) {
      setMode('type'); setError(failure(e));
    } finally {
      setBusy(undefined);
    }
  };

  // the person saved this area themselves, so it is used without the "Is this right?" step
  const useHome = async () => {
    if (!saved) return;
    setBusy('home'); setError(undefined);
    try {
      onSet(await resolveTyped(saved.text));
    } catch (e) {
      setMode('type'); setError(failure(e));
    } finally {
      setBusy(undefined);
    }
  };

  const find = async (e: FormEvent) => {
    e.preventDefault();
    if (!text.trim()) return;
    setBusy('find'); setError(undefined);
    try {
      setFound(await resolveTyped(text.trim()));
      setMode('confirm');
    } catch (err) {
      setError(failure(err));
    } finally {
      setBusy(undefined);
    }
  };

  return (
    <section aria-labelledby="start-title" className="space-y-3 rounded-card border-2 border-primary bg-surface p-4">
      <h2 id="start-title" className="text-xl font-bold">{t('start.title')}</h2>
      {mode === 'choose' && (
        <>
          <p className="text-ink-muted">{t('start.why')}</p>
          {saved && (
            <button type="button" className={primaryBtn} disabled={!!busy} onClick={useHome}>
              <HomeIcon size={20} />
              <span>{busy === 'home' ? t('start.finding') : t('start.useHome')}
                {busy !== 'home' && <span className="block text-sm font-normal">{saved.name}</span>}</span>
            </button>
          )}
          <button type="button" className={saved ? secondaryBtn : primaryBtn} disabled={!!busy} onClick={useDevice}>
            <MapIcon size={20} />{busy === 'gps' ? t('start.locating') : t('start.useDevice')}
          </button>
          <button type="button" className={secondaryBtn} disabled={!!busy} onClick={() => setMode('type')}>{t('start.typeInstead')}</button>
        </>
      )}
      {mode === 'type' && (
        <form onSubmit={find} className="space-y-2">
          <label htmlFor="start-input" className="block font-bold">{t('start.typeLabel')}</label>
          <input id="start-input" value={text} onChange={(e) => setText(e.target.value)} autoComplete="street-address" autoFocus
            placeholder={t('start.placeholder')} aria-describedby="start-hint"
            className="min-h-tap w-full rounded-btn border border-border-strong bg-bg px-3" />
          <p id="start-hint" className="text-sm text-ink-muted">{t('start.hint')}</p>
          <button type="submit" className={primaryBtn} disabled={!text.trim() || !!busy}>{busy === 'find' ? t('start.finding') : t('start.find')}</button>
          <button type="button" className={secondaryBtn} disabled={!!busy} onClick={useDevice}><MapIcon size={20} />{t('start.useDevice')}</button>
        </form>
      )}
      {mode === 'confirm' && found && (
        <div className="space-y-2">
          <p>{t('start.isThisRight')}</p>
          <p className="text-lg font-bold">{found.label}</p>
          {found.precision !== 'address' && <p className="text-sm text-ink-muted">{t(`start.rough.${found.precision}`)}</p>}
          <a href={mapSearchUrl(found)} target="_blank" rel="noreferrer" className="inline-flex min-h-tap items-center gap-1 font-bold text-primary underline">
            {t('start.checkMap')}<ExternalIcon size={16} />
          </a>
          <button type="button" className={primaryBtn} onClick={() => onSet(found)}>{t('start.confirm')}</button>
          <button type="button" className={secondaryBtn} onClick={() => { setMode('type'); setFound(undefined); }}>{t('start.change')}</button>
        </div>
      )}
      {error && <p role="alert" className="rounded-btn bg-warn-soft p-2 text-sm font-bold text-warn">{error}</p>}
      {onCancel && <button type="button" onClick={onCancel} className="min-h-tap px-1 text-ink-muted underline">{t('chat.cancel')}</button>}
    </section>
  );
}

export function StartPointRow({ start, onEdit, disabled }: { start: StartPoint; onEdit: () => void; disabled: boolean }) {
  const { t } = useTranslation();
  return (
    <div className="flex items-center gap-2 rounded-btn bg-neutral-soft py-1 pl-3 pr-1 text-sm">
      <CheckIcon size={18} bold className="shrink-0 text-primary" />
      <span className="text-ink-muted">{t('start.row')}</span>
      <span className="font-bold">{start.label}</span>
      <span className="flex-1" />
      <button type="button" aria-label={t('start.edit')} disabled={disabled} onClick={onEdit}
        className="flex min-h-tap min-w-tap items-center justify-center rounded-full text-ink-muted hover:bg-surface"><PencilIcon size={18} /></button>
    </div>
  );
}
