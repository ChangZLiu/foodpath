import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import '../i18n';
import type { Site } from '../api/types';
import { PrepareList } from '../components/plan';

const site = (extra: Partial<Site>): Site => ({ id: 's', name: 'Little Flower Pantry', service_type: 'pantry', phone: '574-272-7070', ...extra });

describe('what to do before a visit: a numbered list', () => {
  it('the documents first, then the call the place requires, with a button that calls', () => {
    render(<PrepareList site={site({ intake: ['call'] })} documents={['Photo ID', 'proof of address']} />);
    const items = within(screen.getByRole('list', { name: 'Prepare' })).getAllByRole('listitem');
    expect(items[0]).toHaveTextContent('1Bring the following documents with you: Photo ID, proof of address');
    expect(items[1]).toHaveTextContent('2Call them');
    expect(within(items[1]).getByText('The site requires a call ahead before your visit.')).toBeInTheDocument();
    expect(within(items[1]).getByRole('link', { name: 'Call 574-272-7070' })).toHaveAttribute('href', 'tel:5742727070');
  });

  it('an appointment: call or schedule online', () => {
    render(<PrepareList site={site({ intake: ['appointment', 'call'], website: 'https://example.org/book' })} documents={[]} />);
    expect(screen.getByText('No documents needed. This place doesn\'t ask for any ID or papers.')).toBeInTheDocument();
    expect(screen.getByText('Make an appointment')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Call 574-272-7070 to schedule' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Schedule online/ })).toHaveAttribute('href', 'https://example.org/book');
  });

  it('walking in is no step; 2-1-1 when there is no way to reach them', () => {
    render(<PrepareList site={site({ intake: ['walk_in', 'call'] })} documents={[]} eligibility="Seniors 60+" />);
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
    expect(screen.queryByText(/How they take people in/)).toBeNull();
    expect(screen.getByText("Who it's for: Seniors 60+")).toBeInTheDocument();
    render(<PrepareList site={site({ intake: ['appointment'], phone: undefined })} documents={[]} />);
    expect(screen.getByText(/Dial 2-1-1/)).toBeInTheDocument();
  });
});
