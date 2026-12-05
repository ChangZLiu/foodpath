import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ReactNode, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { getProfile } from '../api/account';
import { AUTH_MODE } from '../api/auth';
import { GuestNote, useGuest } from '../components/GuestNote';
import { API_MODE } from '../api/client';
import { savePlan } from '../api/plans';
import { PageHeader } from '../components/Header';
import { PrintIcon, ShareIcon } from '../components/icons';
import { cardContent, cardText } from '../lib/card';
import { canPrint, shareText } from '../platform';
import { useSession } from '../state/session';
import { EmptyPlan } from './PlanPage';

/** "Save to My plans": the plan stays in the account (Account, My plans) to open again later. It needs the account's
 * storage choice: without it, the note says where to turn saving on. */
function useSavePlan(sessionId: string | undefined, enabled: boolean) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const guest = useGuest();      // a guest sees the button greyed out; pressing it says why
  const profile = useQuery({ queryKey: ['profile'], queryFn: getProfile, enabled: enabled && !guest });
  const [off, setOff] = useState(false);
  const [guestTried, setGuestTried] = useState(false);
  const save = useMutation({ mutationFn: () => savePlan(sessionId ?? ''), onSuccess: () => client.invalidateQueries({ queryKey: ['plans'] }) });
  const onSave = () => {
    if (guest) setGuestTried(true);
    else if (profile.data && !profile.data.consents.storage) setOff(true);
    else save.mutate();
  };
  const done = save.isSuccess;
  const button = (
    <button type="button" onClick={onSave} disabled={save.isPending || done || (!sessionId && !guest)} aria-disabled={guest || undefined}
      className={`flex min-h-[52px] items-center justify-center gap-2 rounded-btn border-2 px-3 font-bold disabled:opacity-60 ${
        guest ? 'border-border-strong bg-bg text-ink-muted' : 'border-primary bg-surface text-primary'}`}>
      <SaveIcon size={20} />{t(done ? 'card.saved' : save.isPending ? 'card.saving' : 'card.save')}
    </button>
  );
  const link = (to: string, label: string) => <Link to={to} className="inline-flex min-h-tap items-center font-bold text-primary underline">{t(label)}</Link>;
  const status = (
    <>
      {done && <p role="status" className="text-center text-sm">{t(save.data?.already ? 'card.alreadySaved' : 'card.savedNote')} {link('/plans', 'card.seePlans')}</p>}
      {guestTried && <GuestNote compact text={t('guest.save')} />}
      {off && <p role="status" className="text-center text-sm">{t('card.savingOff')} {link('/account/privacy', 'card.turnOn')}</p>}
      {save.isError && <p role="alert" className="text-center text-sm text-warn">{t('card.saveFailed')}</p>}
    </>
  );
  return { button, status };
}

const SaveIcon = ({ size = 20 }: { size?: number }) => (
  <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M6 3h12a1 1 0 0 1 1 1v17l-7-4-7 4V4a1 1 0 0 1 1-1z" />
  </svg>
);

function Row({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="border-t border-border py-3 first:border-t-0 first:pt-0">
      <dt className="text-sm font-bold uppercase tracking-wider text-ink-muted">{title}</dt>
      <dd className="mt-0.5">{children}</dd>
    </div>
  );
}

export default function CardPage() {
  const { t, i18n } = useTranslation();
  const { plan, record } = useSession();
  const canSave = API_MODE === 'live' && AUTH_MODE !== 'none';
  const saving = useSavePlan(record, canSave);
  const [includeHealth, setIncludeHealth] = useState(false);
  const [note, setNote] = useState<'copied' | 'failed'>();
  if (!plan) return (<><PageHeader title={t('card.title')} backTo="/plan" /><EmptyPlan compact /></>);

  const c = cardContent(plan, includeHealth, t);
  const date = new Date().toLocaleDateString(i18n.language === 'es' ? 'es-US' : 'en-US', { year: 'numeric', month: 'short', day: 'numeric' });
  const share = async () => {
    const r = await shareText(`${t('app.name')} — ${t('card.title')}`, cardText(c, date, t));
    setNote(r === 'copied' ? 'copied' : r === 'failed' ? 'failed' : undefined);
  };
  return (
    <>
      <PageHeader title={t('card.title')} subtitle={t('card.subtitle')} backTo="/plan" />
      <main className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 pb-4">
        {/* the actions first: on a phone the card is longer than the screen */}
        <div className="no-print grid grid-cols-2 gap-2">
          {canSave && saving.button}
          <button type="button" onClick={share} className={`flex min-h-[52px] items-center justify-center gap-2 rounded-btn bg-primary px-3 font-bold text-white ${canSave ? '' : 'col-span-2'}`}><ShareIcon size={20} />{t('card.share')}</button>
          {canPrint() && (
            <button type="button" onClick={() => window.print()} className="col-span-2 flex min-h-[52px] items-center justify-center gap-2 rounded-btn border border-border-strong bg-surface px-3 font-bold text-primary"><PrintIcon size={20} />{t('card.print')}</button>
          )}
        </div>
        {canSave && saving.status}
        {note && <p role="status" className="no-print text-center text-sm">{t(note === 'copied' ? 'card.copied' : canPrint() ? 'card.shareFailed' : 'card.shareFailedApp')}</p>}
        <label className="no-print flex min-h-tap cursor-pointer items-center justify-between gap-3 rounded-card border border-border bg-surface p-3">
          <span><span className="block font-bold">{t('card.includeHealth')}</span><span className="block text-sm text-ink-muted">{t('card.includeHealthHint')}</span></span>
          <input type="checkbox" role="switch" checked={includeHealth} onChange={(e) => setIncludeHealth(e.target.checked)} className="h-7 w-7 shrink-0 accent-primary" />
        </label>
        <article className="print-card rounded-card border-2 border-ink bg-surface p-4" aria-label={t('card.title')}>
          <p className="mb-3 text-lg font-bold">{t('card.heading')}</p>
          <dl>
            <Row title={t('card.seek')}><p className="font-bold">{c.seekTitle}</p>{c.seekDetail && <p>{c.seekDetail}</p>}</Row>
            {c.where.length > 0 && (
              <Row title={t('card.where')}>
                {c.where.map((l, i) => <p key={l} className={i === 0 ? 'font-bold' : undefined}>{l}</p>)}
                {c.also.map((l) => <p key={l} className="mt-1">{l}</p>)}
              </Row>
            )}
            <Row title={t('card.prepare')}>{c.bring.length ? c.bring.map((l) => <p key={l}>{l}</p>) : t('card.noneListed')}</Row>
            {c.travel.length > 0 && <Row title={t('card.getThere')}>{c.travel.map((l) => <p key={l}>{l}</p>)}</Row>}
            {c.checks.length > 0 && <Row title={t('card.check')}><ul className="list-disc pl-5">{c.checks.map((l) => <li key={l}>{l}</li>)}</ul></Row>}
            {c.needs.length > 0 && <Row title={t('card.needs')}>{c.needs.join(', ')}</Row>}
          </dl>
          {c.healthHidden && <p className="mt-2 text-sm italic text-ink-muted">{t('card.healthHidden')}</p>}
          <p className="mt-3 border-t border-border pt-2 text-sm text-ink-muted">{t('card.generated', { date })} · {t('app.disclaimer')}</p>
        </article>
      </main>
    </>
  );
}
