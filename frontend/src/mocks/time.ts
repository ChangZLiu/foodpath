import { formatClock, formatRange, parseClock } from '../lib/hours';

export { formatClock, formatRange };
export const parseClientTime = parseClock;
export const toMinutes = (hhmm: string) => { const [h, m] = hhmm.split(':').map(Number); return h * 60 + m; };

export function daysAgo(date: Date, n: number): string {
  const d = new Date(date);
  d.setDate(d.getDate() - n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function clientNow(): string {
  const now = new URLSearchParams(window.location.search).get('now');
  if (now) return now;
  const d = new Date();
  return `${daysAgo(d, 0)}T${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}
