import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import type { Locale } from './api/types';
import en from './locales/en.json';
import es from './locales/es.json';
import { storage } from './platform';

const saved = storage.get('fp_lang');

i18n.use(initReactI18next).init({
  resources: { en: { translation: en }, es: { translation: es } },
  lng: saved === 'es' ? 'es' : 'en',
  fallbackLng: 'en',
  interpolation: { escapeValue: false },
  initImmediate: false,
});

const syncHtml = (lng: string) => { document.documentElement.lang = lng; };
syncHtml(i18n.language);
i18n.on('languageChanged', (lng) => { storage.set('fp_lang', lng); syncHtml(lng); });

export const currentLocale = (): Locale => (i18n.language === 'es' ? 'es' : 'en');
export default i18n;
