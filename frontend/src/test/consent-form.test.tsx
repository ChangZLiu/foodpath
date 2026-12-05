import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import '../i18n';
import { ConsentDialog } from '../components/ConsentForm';
import { SaveNote } from '../components/chat';

describe('the one-time account setup', () => {
  it('says what is kept and what for, and asks every saving choice together', () => {
    const onDone = vi.fn();
    render(<ConsentDialog busy={false} failed={false} onDone={onDone} />);
    expect(screen.getByRole('dialog', { name: 'Set up your account' })).toBeInTheDocument();
    expect(screen.getByText('We will not use it for any other purpose.')).toBeInTheDocument();
    const health = screen.getByRole('checkbox', { name: /Save my health and situation details/ });
    expect(health).toBeDisabled();                                   // needs the first choice
    fireEvent.click(screen.getByRole('checkbox', { name: /I understand and agree/ }));
    fireEvent.click(health);
    fireEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(onDone).toHaveBeenCalledWith({ storage: true, health: true, history: false, meals: false });
  });

  it('nothing ticked is an answer too', () => {
    const onDone = vi.fn();
    render(<ConsentDialog busy={false} failed={false} onDone={onDone} />);
    expect(screen.getByText(/FoodPath saves nothing and asks every time/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(onDone).toHaveBeenCalledWith({ storage: false, health: false, history: false, meals: false });
  });
});

describe('saving from the chat', () => {
  it('offers "Save for future use" when answers are not saved, and says they are once they are', () => {
    const onSave = vi.fn();
    const { rerender } = render(<SaveNote on={false} busy={false} failed={false} onSave={onSave} />);
    fireEvent.click(screen.getByRole('button', { name: 'Save for future use' }));
    expect(onSave).toHaveBeenCalledOnce();
    rerender(<SaveNote on busy={false} failed={false} onSave={onSave} />);
    expect(screen.getByText("I'll save your answers to your account, so you only answer this once.")).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
  });
});

describe('Save for future use next to Done', () => {
  it('saves and sends the picks in one tap', async () => {
    const { QuestionCard } = await import('../components/chat');
    const onOption = vi.fn(), onSave = vi.fn();
    render(<QuestionCard question={{ id: 'q', text: 'Which documents can you bring?', multi: true, fields: ['available_documents'],
      options: [{ id: 'photo_id', label: 'Photo ID', group: 'documents' }, { id: 'none_documents', label: 'No documents', group: 'documents' }] } as never}
      disabled={false} onOption={onOption} onSkip={() => {}} onSave={onSave} />);
    const save = screen.getByRole('button', { name: 'Save for future use' });
    expect(save).toBeDisabled();                                       // nothing picked yet, like Done
    fireEvent.click(screen.getByRole('button', { name: 'Photo ID' }));
    fireEvent.click(save);
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ id: 'photo_id', label: 'Photo ID' }));
    expect(onOption).not.toHaveBeenCalled();
  });
});
