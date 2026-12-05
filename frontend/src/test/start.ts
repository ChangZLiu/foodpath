import type { StartPoint } from '../api/start';

export const SOUTH_BEND: StartPoint = { lat: 41.675, lon: -86.253, label: '227 W Jefferson Blvd, South Bend, IN 46601', precision: 'address',
  zipcode: '46601', county: 'ST. JOSEPH', map_query: '227 W Jefferson Blvd, South Bend, IN 46601' };

/** Live-mode tests that are about the conversation: the starting point is already set. */
export function presetStart(start: StartPoint = SOUTH_BEND) {
  sessionStorage.setItem('fp_session', JSON.stringify({ history: [], entries: [], inspectOn: false, start }));
}
