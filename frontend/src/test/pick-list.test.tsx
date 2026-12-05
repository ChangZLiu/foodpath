import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import '../i18n';
import { PickList } from '../components/plan';
import type { PickList as Picks } from '../api/types';

const SITE = 'St. Therese Little Flower Catholic Church – Food Pantry';
const foods = ['oatmeal (individual packets)', 'canned vegetables (15 oz)', "mac n' cheese", 'ravioli / SpaghettiOs with meat', 'cereal', 'soup'];

describe('the plan food recommendation', () => {
  it('lists the good picks as bullets, with the day-to-day note', () => {
    const picks: Picks = { conditions: ['high blood pressure'], items: foods.map((food) => ({ food, group: 'take', reason: '' })) };
    render(<PickList picks={picks} site={SITE} />);
    expect(screen.getByRole('heading', { name: `Recommend to take from ${SITE} based on your health condition.` })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Good picks' })).toBeInTheDocument();
    expect(within(screen.getByRole('list')).getAllByRole('listitem').map((li) => li.textContent)).toEqual(
      ['Oatmeal (individual packets)', 'Canned vegetables (15 oz)', "Mac n' cheese", 'Ravioli / SpaghettiOs with meat', 'Cereal', 'Soup']);
    expect(screen.getByText('The pantry’s food list changes from day to day. Take these if you see them.')).toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).toBeNull();
  });

  it('other groups and reasons show when the conditions sort the foods', () => {
    const picks: Picks = { conditions: ['high blood pressure'], items: [
      { food: 'oatmeal', group: 'take', reason: '' },
      { food: 'soup', group: 'go_easy', reason: 'Soup is high in sodium for high blood pressure.' }] };
    render(<PickList picks={picks} site={SITE} />);
    expect(screen.getByRole('heading', { name: 'Go easy on these' })).toBeInTheDocument();
    expect(screen.getByText('Soup is high in sodium for high blood pressure.')).toBeInTheDocument();
  });

  it('lists foods with the person\'s allergens first, with the alert', () => {
    const alert = 'Allergy alert: Peanut butter usually contains peanuts (its USDA standard recipe lists peanut butter). You listed this as an allergy. Check the package label before eating it.';
    const picks: Picks = { conditions: [], items: [
      { food: 'rice', group: 'take', reason: '' }, { food: 'peanut butter', group: 'allergy', reason: alert }] };
    render(<PickList picks={picks} site={SITE} />);
    const headings = screen.getAllByRole('heading', { level: 5 }).map((h) => h.textContent);
    expect(headings).toEqual(['Allergy warning: usually contains your allergens', 'Good picks']);
    expect(screen.getByRole('alert')).toHaveTextContent(alert);
  });
});
