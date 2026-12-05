import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import '../i18n';
import { adaptLiveSite, detailsOf } from '../api/live';
import { SiteFacts } from '../components/SiteFacts';

const researched = {
  site_id: 'lf', name: 'St. Therese Little Flower Food Pantry', provider: 'St. Therese Little Flower Catholic Church', categories: ['Food Assistance'],
  address: '54191 N Ironwood Dr', city: 'South Bend', zipcode: '46635',
  windows: [['thu', 600, 720], ['mon', 540, 660], ['thu', 1020, 1080]], monthly: [['sat', 540, 660, [2, 4], []]],
  hours_note: 'Closed the week of Thanksgiving', eligibility: ['senior'], document_requirements: ['photo_id', 'proof_of_address'],
  intake_methods: ['walk_in', 'call'], visit_limit: 'once a month', zip_limits: ['46635', '46637'], rules: ['Bring your own bags'],
  updated_at: '2026-10-01', checked_at: '2026-11-09',
};

describe('what every place shows', () => {
  it('reads the organization, serving times, requirements and the check date', () => {
    const d = detailsOf(researched);
    expect(d.organization).toBe('St. Therese Little Flower Catholic Church');
    expect(d.schedule).toEqual(['Mon 9:00 AM – 11:00 AM', 'Thu 10:00 AM – 12:00 PM, 5:00 PM – 6:00 PM', '2nd and 4th Sat 9:00 AM – 11:00 AM']);
    expect(d.hoursNote).toBe('Closed the week of Thanksgiving');
    expect(d.requirements[0]).toBe('For: seniors');
    expect(d.requirements).toContain('Call first');                        // walking in is not a requirement
    expect(d.requirements).toEqual(expect.arrayContaining(['Limit: once a month', 'Only for ZIP codes 46635, 46637', 'Bring your own bags']));
    expect(d).toMatchObject({ verified: '2026-11-09', verifiedBy: 'research' });
    const plain = detailsOf({ site_id: 'x', name: 'Pantry', categories: [], updated_at: '2026-10-01T00:00:00', document_requirements: ['none'] });
    expect(plain).toMatchObject({ organization: 'Pantry', schedule: [], requirements: [], verified: '2026-10-01', verifiedBy: 'directory' });
  });

  it('shows the five facts on each place', () => {
    render(<SiteFacts site={adaptLiveSite(researched)} />);
    for (const label of ['Organization', 'Address', 'Serving times', 'To get food', 'Info checked']) expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.getByText('St. Therese Little Flower Catholic Church')).toBeInTheDocument();
    expect(screen.getByText(/54191 N Ironwood Dr, South Bend/)).toBeInTheDocument();
    expect(screen.getByText('Nov 9, 2026 (we checked it)')).toBeInTheDocument();
  });
});
