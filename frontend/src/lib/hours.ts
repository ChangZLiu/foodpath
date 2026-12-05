/** Clock helpers shared by the live adapter and the mock. Wall-clock only: an ISO time's offset is ignored. */
export const DAY_KEYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'] as const;
export type DayKey = (typeof DAY_KEYS)[number];

export function formatClock(minutes: number): string {
  const m = minutes % 1440;
  const h24 = Math.floor(m / 60);
  const h = h24 % 12 || 12;
  return `${h}:${String(m % 60).padStart(2, '0')} ${h24 < 12 ? 'AM' : 'PM'}`;
}

export const formatRange = (start: number, end: number) => `${formatClock(start)} – ${formatClock(end)}`;

export function parseClock(iso: string): { day: number; minutes: number; date: Date } {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso);
  const date = m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) : new Date();
  return { day: date.getDay(), minutes: date.getHours() * 60 + date.getMinutes(), date };
}
