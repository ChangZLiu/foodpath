import { useTranslation } from 'react-i18next';
import { useOnline } from '../lib/useOnline';
import { OfflineIcon } from './icons';

export function OfflineBanner() {
  const { t } = useTranslation();
  if (useOnline()) return null;
  return <div role="status" className="flex items-center gap-2 bg-ink px-4 py-2 text-sm text-white"><OfflineIcon size={18} />{t('app.offline')}</div>;
}

export function Disclaimer() {
  const { t } = useTranslation();
  return <p className="no-print bg-bg px-4 py-1.5 text-center text-sm text-ink-muted">{t('app.disclaimer')}</p>;
}
