// Every translation key the app shows as text must be text in each language: a key that names a group of keys
// ("chat.why") renders as "key 'chat.why (en)' returned an object instead of string".
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import en from '../locales/en.json';
import es from '../locales/es.json';

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) return f === 'test' ? [] : files(p);
    return /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f) ? [p] : [];
  });
}

// src/api/live.ts looks its keys up under "live."
function used(): string[] {
  const keys = new Set<string>();
  for (const f of files('src')) {
    const prefix = f.endsWith(join('api', 'live.ts')) ? 'live.' : '';
    for (const m of readFileSync(f, 'utf8').matchAll(/\bt\(\s*['"]([a-zA-Z0-9_.]+)['"]([^)\n]*)/g)) {
      if (!m[2].includes('returnObjects')) keys.add(prefix + m[1]);   // asked for as a list on purpose
    }
  }
  return [...keys].sort();
}

function lookup(doc: unknown, key: string): string {
  const parts = key.split('.');
  const last = parts.pop()!;
  const node = parts.reduce<unknown>((n, p) => (n && typeof n === 'object' ? (n as Record<string, unknown>)[p] : undefined), doc);
  if (!node || typeof node !== 'object') return 'missing';
  const obj = node as Record<string, unknown>;
  if (typeof obj[last] === 'string') return 'text';
  if (obj[last] !== undefined) return 'group';
  return Object.keys(obj).some((k) => k.startsWith(`${last}_`)) ? 'text' : 'missing';   // plurals: key_one, key_other
}

describe('translation keys', () => {
  it.each([['en', en], ['es', es]])('every key used as text is text in %s', (_, doc) => {
    const keys = used();
    expect(keys.length).toBeGreaterThan(100);
    expect(keys.filter((k) => lookup(doc, k) !== 'text')).toEqual([]);
  });
});
