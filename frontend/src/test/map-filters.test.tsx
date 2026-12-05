import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { liveSitesPath } from '../api/live';
import { renderApp } from './renderApp';

describe('the map filters', () => {
  it('asks for places that need only the documents you have, open to who you are', () => {
    const q = new URLSearchParams(liveSitesPath('today', 'meals', 'ST. JOSEPH', '2026-11-16T10:00', undefined, undefined,
      { documents: ['photo_id', 'proof_of_address'], eligibility: ['senior', 'family'] }).split('?')[1]);
    expect(q.getAll('document')).toEqual(['photo_id', 'proof_of_address']);
    expect(q.getAll('eligibility')).toEqual(['senior', 'family']);
    expect(q.get('day')).toBe('mon');
    const none = new URLSearchParams(liveSitesPath('week', 'meals', 'X', '2026-11-16T10:00', undefined, undefined, { documents: ['nothing'] }).split('?')[1]);
    expect(none.getAll('document')).toEqual(['nothing']);
    expect(none.get('day')).toBeNull();                                  // any day
  });

  it('is a few dropdowns: day, documents, open to, sort, within', async () => {
    renderApp('/map');
    expect(await screen.findByLabelText('Day')).toHaveAttribute('type', 'date');
    expect(screen.getByLabelText('Sort by')).toHaveDisplayValue('Distance');
    expect(screen.getByLabelText('Travel time')).toHaveDisplayValue('No limit');
    expect(screen.getByLabelText("Documents you have: Don't filter")).toBeInTheDocument();
    expect(screen.getByLabelText('Open to: Everyone')).toBeInTheDocument();

    await userEvent.click(screen.getByLabelText("Documents you have: Don't filter"));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Photo ID (license, passport)' }));
    expect(screen.getByLabelText('Documents you have: Photo ID (license, passport)')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('checkbox', { name: 'I have none' }));            // "none" replaces the others
    expect(screen.getByRole('checkbox', { name: 'Photo ID (license, passport)' })).not.toBeChecked();
    expect(screen.getByLabelText('Documents you have: I have none')).toBeInTheDocument();

    await userEvent.click(screen.getByLabelText('Open to: Everyone'));
    const choices = screen.getAllByRole('checkbox').filter((c) => c.closest('details')?.querySelector('#map-open'));
    expect(choices[0]).toHaveAccessibleName('Everyone');                                  // "Everyone" first, ticked
    expect(choices[0]).toBeChecked();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Senior (60+)' }));
    expect(screen.getByLabelText('Open to: Senior (60+)')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Everyone' })).not.toBeChecked();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Everyone' }));            // back to no filter
    expect(screen.getByRole('checkbox', { name: 'Senior (60+)' })).not.toBeChecked();
    expect(screen.getByLabelText('Open to: Everyone')).toBeInTheDocument();

    // within so many minutes, by one way of getting there; food only, so no "Show" choice
    expect(screen.getByLabelText('Getting there')).toHaveDisplayValue('Walking');
    expect([...(screen.getByLabelText('Getting there') as HTMLSelectElement).options].map((o) => o.text)).toEqual(['Walking', 'Bike', 'Bus or train', 'Car']);
    await userEvent.selectOptions(screen.getByLabelText('Travel time'), '20');
    await userEvent.selectOptions(screen.getByLabelText('Getting there'), 'drive');
    expect(screen.getByLabelText('Getting there')).toHaveDisplayValue('Car');
    expect([...(screen.getByLabelText('Sort by') as HTMLSelectElement).options].map((o) => o.text)).toEqual(['Distance', 'Travel time']);
    expect(screen.queryByLabelText('Show')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Clear date' }));
    expect(screen.getByLabelText('Day')).toHaveValue('');
    expect(screen.getByText('Places open any day of the week.')).toBeInTheDocument();
  });
});
