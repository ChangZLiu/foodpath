import type { TFunction } from 'i18next';
import { ApiError } from '../api/client';

export function errorMessage(err: unknown, t: TFunction): string {
  if (err instanceof ApiError && err.message) return err.message;
  const code = err instanceof ApiError ? err.code : '';
  return code === 'TIMEOUT' ? t('errors.timeout') : code === 'NETWORK' ? t('errors.network') : t('errors.generic');
}

/** `unresolved` means the engine needs different words: resending the same message would fail the same way. */
export const canRetry = (err: unknown) => !(err instanceof ApiError && err.code === 'unresolved');
