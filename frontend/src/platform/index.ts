/**
 * Everything that differs between the browser and the native shell lives here, so pages never touch a device API directly.
 * The iOS/Android apps are this same web build inside Capacitor; replace a function body here with the matching Capacitor
 * plugin (Preferences or Keychain, Share, Geolocation) if the WebView version is not good enough. See README "Mobile apps".
 */
interface CapacitorGlobal { isNativePlatform?: () => boolean }

export const isNative = (): boolean =>
  Boolean((window as unknown as { Capacitor?: CapacitorGlobal }).Capacitor?.isNativePlatform?.());

/** The phone-app layout: inside the native shell (Capacitor). Pages read it to drop web-only chrome (the disclaimer
 * bar, the header's sign-out) and give the screen to the conversation; the website keeps its own layout. */
export const appView = (): boolean => isNative();

/** Session-scoped storage. Blocked storage (private modes, some WebViews) must never break the app. */
export const storage = {
  get(key: string): string | null {
    try { return sessionStorage.getItem(key); } catch { return null; }
  },
  set(key: string, value: string): void {
    try { sessionStorage.setItem(key, value); } catch { /* keeps working in memory */ }
  },
  remove(key: string): void {
    try { sessionStorage.removeItem(key); } catch { /* nothing to remove */ }
  },
};

export type ShareResult = 'shared' | 'copied' | 'cancelled' | 'failed';

export async function shareText(title: string, text: string): Promise<ShareResult> {
  if (typeof navigator.share === 'function') {
    try {
      await navigator.share({ title, text });
      return 'shared';
    } catch (e) {
      if ((e as Error).name === 'AbortError') return 'cancelled';
    }
  }
  try {
    await navigator.clipboard.writeText(text);
    return 'copied';
  } catch {
    return 'failed';
  }
}

/** WKWebView and Android WebView ignore window.print(), so the print button only shows in browsers. */
export const canPrint = (): boolean => !isNative();

export const getPosition = (options: PositionOptions): Promise<GeolocationPosition> =>
  new Promise((resolve, reject) => {
    if (!navigator.geolocation) { reject(new Error('unavailable')); return; }
    navigator.geolocation.getCurrentPosition(resolve, reject, options);
  });
