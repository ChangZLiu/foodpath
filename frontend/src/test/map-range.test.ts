import { describe, expect, it } from 'vitest';
import { liveAdaptSites, liveSitesPath } from '../api/live';

describe('the map search range', () => {
  it('asks for places within the minutes by the chosen ways, from the starting point only', () => {
    const near = { lat: 41.6762, lon: -86.252 };
    const q = new URLSearchParams(liveSitesPath('week', 'meals', undefined, '2026-11-10T10:00', near, { modes: ['walk', 'transit'], minutes: 60 }).split('?')[1]);
    expect(q.getAll('mode')).toEqual(['walk', 'transit']);
    expect(q.get('within')).toBe('60');
    expect(liveSitesPath('week', 'meals', 'ST. JOSEPH', '2026-11-10T10:00', undefined, { modes: ['walk'], minutes: 60 })).not.toContain('within');
  });

  it('shows each place with its timed trip', () => {
    const [s] = liveAdaptSites({ sites: [{ site_id: 'a', name: 'Pantry', categories: ['Food Assistance'], distance_miles: 0.5,
      travel: { walk_min: 12, modes: ['walk'] } }] });
    expect(s.travel_text).toMatch(/12 min/);
  });
});
