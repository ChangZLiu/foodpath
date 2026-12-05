import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSession } from '../state/session';
import { CloseIcon } from './icons';

const LONG_PRESS_MS = 800;
const InspectorContext = createContext<{ open: boolean; setOpen: (o: boolean) => void } | null>(null);

export function InspectorProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const value = useMemo(() => ({ open, setOpen }), [open]);
  return <InspectorContext.Provider value={value}>{children}</InspectorContext.Provider>;
}

const useInspectorCtx = () => {
  const ctx = useContext(InspectorContext);
  if (!ctx) throw new Error('InspectorProvider missing');
  return ctx;
};

export function useInspectorLongPress() {
  const { setOpen } = useInspectorCtx();
  const { setInspectOn } = useSession();
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const cancel = useCallback(() => clearTimeout(timer.current), []);
  const start = useCallback(() => {
    timer.current = setTimeout(() => { setInspectOn(true); setOpen(true); }, LONG_PRESS_MS);
  }, [setInspectOn, setOpen]);
  return { onPointerDown: start, onPointerUp: cancel, onPointerLeave: cancel, onPointerCancel: cancel };
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-border py-3">
      <h3 className="mb-1 text-sm font-bold uppercase tracking-wider text-ink-muted">{title}</h3>
      {children}
    </section>
  );
}

export function Inspector() {
  const { t } = useTranslation();
  const { inspectOn, setInspectOn, inspect, meta, plan } = useSession();
  const { open, setOpen } = useInspectorCtx();
  const close = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    close.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, setOpen]);

  if (!inspectOn) return null;
  const hasData = !!(meta || inspect);
  return (
    <>
      <div className="no-print flex items-center justify-between bg-ink px-4 text-sm text-white">
        <span>{t('inspector.title')}</span>
        <button type="button" onClick={() => setOpen(true)} className="min-h-tap px-2 font-bold underline">{t('inspector.open')}</button>
      </div>
      {open && (
        <div className="no-print fixed inset-0 z-[1001] flex justify-end bg-ink/30" onClick={() => setOpen(false)}>
          <div role="dialog" aria-modal="true" aria-labelledby="inspector-title" onClick={(e) => e.stopPropagation()}
            className="h-full w-full max-w-sm overflow-y-auto bg-surface p-4 pt-[calc(1rem+env(safe-area-inset-top))] shadow-xl">
            <div className="flex items-start justify-between">
              <div><h2 id="inspector-title" className="text-xl font-bold">{t('inspector.title')}</h2><p className="text-sm text-ink-muted">{t('inspector.subtitle')}</p></div>
              <button ref={close} type="button" aria-label={t('inspector.close')} onClick={() => setOpen(false)}
                className="flex min-h-tap min-w-tap items-center justify-center rounded-full hover:bg-neutral-soft"><CloseIcon /></button>
            </div>
            {!hasData ? <p className="mt-4">{t('inspector.empty')}</p> : (
              <div className="mt-2 text-sm">
                {!!inspect?.needs?.length && (
                  <Section title={t('inspector.needs')}>
                    <ul className="space-y-1">{inspect.needs.map((n) => (
                      <li key={n.id}><span className="font-bold">{n.label}</span> <span className="rounded-[999px] bg-neutral-soft px-2">{n.status}</span>
                        {n.how && <span className="text-ink-muted"> · {n.how}</span>}</li>
                    ))}</ul>
                  </Section>
                )}
                {!!inspect?.evidence?.length && (
                  <Section title={t('inspector.evidence')}>
                    <ul className="list-disc space-y-1 pl-4">{inspect.evidence.map((e, i) => (
                      <li key={i}>{e.fact}{e.source && <span className="text-ink-muted"> — {e.source.name}{e.source.updated_at ? `, ${e.source.updated_at}` : ''}</span>}</li>
                    ))}</ul>
                  </Section>
                )}
                {!!inspect?.unresolved?.length && (
                  <Section title={t('inspector.unresolved')}>
                    <ul className="space-y-2">{inspect.unresolved.map((u) => (
                      <li key={u.id}><span className="rounded-[999px] bg-info-soft px-2 font-bold text-info">{u.kind}</span> {u.text}
                        {u.consequence && <p className="text-ink-muted">→ {u.consequence}</p>}</li>
                    ))}</ul>
                  </Section>
                )}
                <Section title={t('inspector.plan')}>
                  <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                    <dt className="text-ink-muted">{t('inspector.planId')}</dt><dd>{inspect?.plan_id ?? plan?.id ?? t('inspector.none')}</dd>
                    <dt className="text-ink-muted">{t('inspector.lastChanges')}</dt><dd>{inspect?.last_changes?.join('; ') || t('inspector.none')}</dd>
                    <dt className="text-ink-muted">{t('inspector.questionsAsked')}</dt><dd>{plan?.questions_asked ?? 0}</dd>
                  </dl>
                </Section>
                {meta && (
                  <Section title={t('inspector.meta')}>
                    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 font-mono text-[14px]">
                      {Object.entries(meta).map(([k, v]) => (
                        <div key={k} className="contents"><dt className="text-ink-muted">{k}</dt><dd className="break-all">{String(v)}{k === 'latency_ms' ? ' ms' : ''}</dd></div>
                      ))}
                    </dl>
                  </Section>
                )}
                {inspect && (
                  <details className="border-t border-border py-3"><summary className="min-h-tap cursor-pointer font-bold">{t('inspector.raw')}</summary>
                    <pre className="mt-2 overflow-x-auto rounded-btn bg-neutral-soft p-2 text-[13px]">{JSON.stringify(inspect, null, 2)}</pre></details>
                )}
              </div>
            )}
            <button type="button" onClick={() => { setOpen(false); setInspectOn(false); }}
              className="mt-2 min-h-tap rounded-btn border border-border-strong px-4 font-bold">{t('inspector.off')}</button>
          </div>
        </div>
      )}
    </>
  );
}
