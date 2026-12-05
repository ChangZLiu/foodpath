import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { renderApp } from './renderApp';

describe('account tab', () => {
  it('is in the bottom navigation', async () => {
    renderApp();
    await userEvent.click(await screen.findByRole('link', { name: /Account/ }));
    expect(await screen.findByRole('heading', { name: 'Your account' })).toBeInTheDocument();
  });

  it('is a menu of pages, each opening on its own', async () => {
    renderApp('/account');
    await userEvent.click(await screen.findByRole('link', { name: /Needs and health/ }));
    expect(await screen.findByRole('heading', { name: 'Needs and health', level: 1 })).toBeInTheDocument();
    expect(screen.queryByLabelText('People in your household')).not.toBeInTheDocument();   // that is "About you"
    expect(screen.getByRole('link', { name: /Account/ })).toHaveAttribute('aria-current', 'page');
  });

  it('saves basic information and home area, and shows them again', async () => {
    renderApp('/account/about');
    await userEvent.type(await screen.findByLabelText('People in your household'), '3');
    expect(screen.queryByLabelText('County')).not.toBeInTheDocument();      // asked only after consent
    await userEvent.click(screen.getByLabelText('Save my home area'));
    await userEvent.selectOptions(await screen.findByLabelText('County'), 'MARION');
    await userEvent.type(screen.getByLabelText('ZIP code'), '46204');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
  });

  it('saves needs and health on their page', async () => {
    renderApp('/account/health');
    await userEvent.click(await screen.findByRole('button', { name: 'Bus or train' }));     // tap what you can use
    expect(screen.getByRole('button', { name: 'Bus or train' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Photo ID' })).toBeDisabled();                   // needs the health consent
    await userEvent.click(screen.getByLabelText('Save my health and situation details'));
    await userEvent.click(await screen.findByLabelText('Halal'));
    await userEvent.click(screen.getByRole('button', { name: 'Photo ID' }));
    await userEvent.click(screen.getByRole('button', { name: 'Diabetes' }));
    expect(screen.getByRole('button', { name: 'Diabetes' })).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));    // second save uses the new version
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
  });

  it('withdrawing a consent hides and clears that section', async () => {
    renderApp('/account/about');
    await userEvent.click(await screen.findByLabelText('Save my home area'));
    await userEvent.type(await screen.findByLabelText('City'), 'Riverton');
    await userEvent.click(screen.getByLabelText('Save my home area'));
    expect(screen.queryByLabelText('City')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
  });

  it('saves eligibility tags, which appear only with the health consent', async () => {
    renderApp('/account/health');
    expect(screen.queryByRole('button', { name: 'Senior (60+)' })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByLabelText('Save my health and situation details'));
    const senior = await screen.findByRole('button', { name: 'Senior (60+)' });
    await userEvent.click(senior);
    await userEvent.click(screen.getByRole('button', { name: 'Living with a disability' }));
    expect(senior).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    const saved = JSON.parse(sessionStorage.getItem('fp_mock_profile') ?? '{}');
    expect(saved.health.eligibility).toEqual(['senior', 'disability']);
    expect(saved.health.disability).toBe(true);                       // the older flag follows the tag
  });

  it('saves food allergies, which appear only with the health consent', async () => {
    renderApp('/account/health');
    expect(screen.queryByRole('button', { name: 'Peanuts' })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByLabelText('Save my health and situation details'));
    await userEvent.click(await screen.findByRole('button', { name: 'Peanuts' }));
    await userEvent.click(screen.getByRole('button', { name: 'Milk' }));
    expect(screen.getByRole('button', { name: 'Peanuts' })).toHaveAttribute('aria-pressed', 'true');
    await userEvent.type(screen.getByLabelText('Other allergies'), 'strawberries, mustard');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    const saved = JSON.parse(sessionStorage.getItem('fp_mock_profile') ?? '{}');
    expect(saved.health.allergies).toEqual(['milk', 'peanuts']);              // in the list's order
    expect(saved.health.allergies_other).toEqual(['strawberries', 'mustard']);
  });

  it('shows no password form for the demo account', async () => {
    renderApp('/account/signin');
    await screen.findByRole('heading', { name: 'Sign-in and security', level: 1 });
    expect(screen.queryByRole('button', { name: 'Change password' })).not.toBeInTheDocument();
  });
});
