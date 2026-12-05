import type { ReactNode } from 'react';

export function Banner({ kind = 'info', children }: { kind?: 'info' | 'warn' | 'ok'; children: ReactNode }) {
  const cls = { info: 'bg-info-soft text-info', warn: 'bg-warn-soft text-warn', ok: 'bg-primary-soft text-primary' }[kind];
  return <div role={kind === 'warn' ? 'alert' : 'status'} className={`rounded-btn px-4 py-3 text-sm ${cls}`}>{children}</div>;
}

export function Spinner({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="flex items-center gap-3 text-ink-muted" role="status">
      <span className="h-5 w-5 animate-spin rounded-full border-2 border-primary border-t-transparent" aria-hidden />
      {label}
    </div>
  );
}

export function prettyDate(iso: string): string {
  if (!iso) return '';
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
}
