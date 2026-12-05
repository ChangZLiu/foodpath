import { useEffect, useState } from 'react';

const TYPING = 'textarea, select, input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=range])';

/** True while a text field has focus, which on a phone means the on-screen keyboard is up. The phone app hides its tab
 * bar then (as native apps do), so the field and the message being written keep the room above the keyboard. */
export function useKeyboardOpen(enabled = true): boolean {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!enabled) return undefined;
    const check = () => setOpen(!!(document.activeElement as Element | null)?.matches?.(TYPING));
    const later = () => setTimeout(check, 0);       // focus moving between two fields: never a flash of the tab bar
    document.addEventListener('focusin', check);
    document.addEventListener('focusout', later);
    return () => { document.removeEventListener('focusin', check); document.removeEventListener('focusout', later); };
  }, [enabled]);
  return enabled && open;
}
