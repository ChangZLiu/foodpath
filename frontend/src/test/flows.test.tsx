import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { renderApp } from './renderApp';

const tap = async (name: string | RegExp) => userEvent.click(await screen.findByRole('button', { name }));
const open = async (name: string | RegExp) => userEvent.click(await screen.findByRole('link', { name }));

async function scenarioA() {
  renderApp();
  await tap('I need food today');
  await tap('No');
  await tap('Diabetes');
}
const step = (n: number, name: string) => screen.findByRole('region', { name: `Step ${n} of 3: ${name}` });

describe('scenario A', () => {
  it('reaches a plan without typing and shows the checks', async () => {
    renderApp();
    expect(screen.getByText(/sent to a securely hosted AI service/)).toBeInTheDocument();
    await tap('I need food today');
    expect(await screen.findByText(/If you can cook, a pantry/)).toBeInTheDocument();
    await tap('No');
    await tap('Diabetes');
    expect(await screen.findByText('2 questions asked')).toBeInTheDocument();
    await open(/See your plan/);
    const go = await step(2, 'Go');
    expect(within(go).getByText('Today’s hours aren’t confirmed.')).toBeInTheDocument();
    expect(within(go).getByText(/you could miss this meal/)).toBeInTheDocument();
    expect(within(go).getByRole('link', { name: /Call/ })).toHaveAttribute('href', 'tel:3175550142');
    expect(within(go).getByRole('link', { name: /Check source/ })).toBeInTheDocument();
    expect(within(go).getByText(/Free/)).toBeInTheDocument();
    expect(within(go).getByText('Leave by 11:10 AM, arrive by 11:15 AM')).toBeInTheDocument();
    expect(within(go).getByRole('link', { name: /Directions/ }).getAttribute('href')).toContain('travelmode=walking');
    expect(within(await step(1, 'Prepare')).getByText(/No documents needed\./)).toBeInTheDocument();     // said even when none
  });

  it('labels steps, toggles done and links the banner', async () => {
    await scenarioA();
    await open(/See your plan/);
    await step(1, 'Prepare'); await step(3, 'Eat');
    const one = await step(1, 'Prepare');
    await userEvent.click(within(one).getByRole('button', { name: 'Mark done' }));
    expect(within(one).getByRole('button', { name: 'Done' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Step 2' })).toBeInTheDocument();
  });
});

describe('other scenarios', () => {
  it('B: places that do not work lead back to the answers to loosen, not a new search', async () => {
    await scenarioA();
    await open(/See your plan/);
    expect(screen.queryByRole('button', { name: "It's closed" })).not.toBeInTheDocument();
    await tap("Listed places don't work for me");
    const card = await screen.findByRole('region', { name: "Let's find more places" });
    const answers = within(card).getAllByRole('button').filter((b) => b.textContent !== 'Not now');
    expect(answers.length).toBeGreaterThan(0);
    expect(screen.getByText('2 questions asked')).toBeInTheDocument();              // the conversation is all still there
    await userEvent.click(answers[0]);
    expect(await screen.findByText('Pick a new answer:')).toBeInTheDocument();       // that answer's editor, in place
    expect(screen.queryByRole('region', { name: "Let's find more places" })).not.toBeInTheDocument();
  });

  it('C: answers a knowledge question without a plan', async () => {
    renderApp();
    await tap('What does low sodium mean?');
    expect(await screen.findByText(/140 mg of sodium/)).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /U.S. FDA/ })).not.toBeInTheDocument();      // no source chips in answers
    expect(screen.getByRole('button', { name: 'Find low-sodium meals near me' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('link', { name: 'Plan' }));
    expect(await screen.findByText('No plan yet')).toBeInTheDocument();
  });

  it('D: explains why the closer place was ruled out', async () => {
    renderApp();
    await tap('Where can I eat tonight?');
    await tap('No');
    await open(/See your plan/);
    expect(await screen.findByRole('heading', { name: 'Go to Eastside Supper Table' })).toBeInTheDocument();
    expect(screen.getByText(/Downtown Evening Meal is closer but checks photo ID/)).toBeInTheDocument();
    expect(screen.getByText('Bus 10 · about 8 min, including a short walk')).toBeInTheDocument();
  });

  it('E: skip shows the assumption, and Answer in chat corrects it', async () => {
    renderApp();
    await tap('I need food today');
    await tap('Skip');
    await tap('None of these');
    expect(await screen.findByText('Skipped')).toBeInTheDocument();
    await open(/See your plan/);
    expect(await screen.findByRole('button', { name: "Assumed: Can't cook. Change in chat" })).toBeInTheDocument();
    await tap('Answer in chat');
    expect(await screen.findByText('Pick a new answer:')).toBeInTheDocument();
    await tap('Yes');
    expect(await screen.findByText('(changed)')).toBeInTheDocument();
    expect(await screen.findByText('Market Street Food Pantry · 0.4 mi')).toBeInTheDocument();
  });

  it('free text goes straight to the plan', async () => {
    renderApp();
    await userEvent.type(screen.getByLabelText('Message'), "I need food today, I can't cook and I have diabetes{Enter}");
    expect(await screen.findByText('Low-sugar hot meal')).toBeInTheDocument();
  });

  it('corrects an answer with the pencil', async () => {
    await scenarioA();
    await tap('Change answer to “Health needs”');
    await tap('High blood pressure');
    expect(await screen.findByText('(changed)')).toBeInTheDocument();
    expect(await screen.findByText('Low-salt hot meal')).toBeInTheDocument();
  });

  it('shows the server error and retries', async () => {
    renderApp('/chat', '?now=2026-10-15T10:30&fail=once');
    await tap('I need food today');
    expect(await screen.findByText('FoodPath is busy right now. Please try again.')).toBeInTheDocument();
    await tap('Try again');
    expect(await screen.findByText('Can you cook or heat food today?')).toBeInTheDocument();
  });

  it('a failed turn offers retry and start over, and greys the plan', async () => {
    renderApp('/chat', '?now=2026-10-15T10:30&fail=once');
    await tap('I need food today');
    expect(await screen.findByText('Plan not available')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /See your plan/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('link', { name: 'Plan' }));
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument();
    await tap('Start over');
    expect(await screen.findByRole('heading', { name: 'What do you need today?' })).toBeInTheDocument();
  });

  it('no match: gives the reason and shows no plan to choose', async () => {
    renderApp('/chat', '?now=2026-10-15T10:30&fail=noplan');
    await tap('I need food today');
    await tap('No');
    await tap('Diabetes');
    expect(await screen.findByText('I could not find a place that matches all of your requirements.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /See your plan/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('link', { name: 'Plan' }));
    expect(await screen.findByText('Food Assistance: No place matched these requirements.')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Your steps' })).not.toBeInTheDocument();
    await tap('Start over');
    expect(await screen.findByRole('heading', { name: 'What do you need today?' })).toBeInTheDocument();
  });

  it('inspector shows the record', async () => {
    renderApp('/chat', '?now=2026-10-15T10:30&inspect=1');
    await tap('Open inspector');
    expect(screen.getByText('Send a message to see the shared record.')).toBeInTheDocument();
    await userEvent.keyboard('{Escape}');
    await tap('I need food today');
    await tap('No');
    await tap('Diabetes');
    await screen.findByText('2 questions asked');
    await tap('Open inspector');
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('mock-multi-agent')).toBeInTheDocument();
    expect(within(dialog).getByText('plan-1')).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Close inspector' })).toHaveFocus());
  });

  it('action card hides health by default', async () => {
    await scenarioA();
    await open(/See your plan/);
    await open('Save or share');
    const card = await screen.findByRole('article', { name: 'Action card' });
    expect(card).toHaveTextContent('A free hot meal');
    expect(card).toHaveTextContent('Health details hidden.');
    expect(card).not.toHaveTextContent('Diabetes');
    await userEvent.click(screen.getByRole('switch'));
    expect(card).toHaveTextContent('Low-sugar hot meal');
    expect(card).toHaveTextContent('Diabetes');
  });
});
