import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { renderApp } from './renderApp';

const log = () => screen.getByRole('log');

describe('start over and editing earlier messages', () => {
  it('offers Start over once there is a conversation, and clears it after confirming', async () => {
    renderApp();
    expect(screen.queryByRole('button', { name: 'Start over and clear the conversation' })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: 'I need food today' }));
    await screen.findByText(/If you can cook, a pantry/);
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    await userEvent.click(screen.getByRole('button', { name: 'Start over and clear the conversation' }));
    expect(within(log()).getByText('I need food today')).toBeInTheDocument();          // cancelled: nothing cleared
    await userEvent.click(screen.getByRole('button', { name: 'Start over and clear the conversation' }));
    expect(await screen.findByRole('button', { name: 'I need food today' })).toBeInTheDocument();   // back to the start screen
    expect(screen.queryByRole('button', { name: 'Start over and clear the conversation' })).not.toBeInTheDocument();
    confirm.mockRestore();
  });

  it('edits the first message and redoes the conversation from there', async () => {
    renderApp();
    await userEvent.click(await screen.findByRole('button', { name: 'I need food today' }));
    await screen.findByText(/If you can cook, a pantry/);
    await userEvent.click(screen.getByRole('button', { name: 'Edit this message' }));
    const box = screen.getByLabelText('Your message');
    await userEvent.clear(box);
    await userEvent.type(box, 'I need a hot meal tonight');
    await userEvent.click(screen.getByRole('button', { name: 'Send change' }));
    expect(await within(log()).findByText('I need a hot meal tonight')).toBeInTheDocument();
    expect(within(log()).queryByText('I need food today')).not.toBeInTheDocument();
    expect(within(log()).getByText('(changed)')).toBeInTheDocument();
  });
});
