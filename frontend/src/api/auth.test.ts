import { describe, expect, it } from 'vitest';
import { toE164 } from './auth';

describe('toE164', () => {
  it('normalizes US numbers and keeps international ones', () => {
    expect(toE164('317-555-0142')).toBe('+13175550142');
    expect(toE164('(317) 555 0142')).toBe('+13175550142');
    expect(toE164('1 317 555 0142')).toBe('+13175550142');
    expect(toE164('+44 20 7946 0958')).toBe('+442079460958');
    expect(toE164('')).toBe('');
  });
  it('rejects what it cannot read', () => {
    expect(toE164('555-0142')).toBeNull();
    expect(toE164('+12')).toBeNull();
  });
});
