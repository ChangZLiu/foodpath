import { createContext, ReactNode, useCallback, useContext, useMemo, useRef, useState } from 'react';
import { API_MODE, roundLocation } from '../api/client';
import type { LatLng } from '../api/types';
import { DEMO_CENTER, DEMO_RADIUS_KM } from '../config/app';
import { distanceMeters } from '../lib/geo';
import { getPosition } from '../platform';

export type LocationSource = 'pending' | 'device' | 'fallback' | 'far';
interface Located { location: LatLng; source: LocationSource }
interface Ctx extends Located { ensureLocation: () => Promise<Located> }

const LocationContext = createContext<Ctx | null>(null);

export function LocationProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<Located>({ location: DEMO_CENTER, source: 'pending' });
  const started = useRef<Promise<Located>>();

  const ensureLocation = useCallback(() => {
    started.current ??= getPosition({ enableHighAccuracy: false, timeout: 8000, maximumAge: 600000 }).then(
      (pos): Located => {
        const location = roundLocation({ lat: pos.coords.latitude, lng: pos.coords.longitude });
        // The demo data only covers Indianapolis; the live directory isn't limited to it.
        if (API_MODE === 'mock' && distanceMeters(location, DEMO_CENTER) > DEMO_RADIUS_KM * 1000) return { location: DEMO_CENTER, source: 'far' };
        return { location, source: 'device' };
      },
      (): Located => ({ location: DEMO_CENTER, source: 'fallback' }),
    ).then((r) => { setState(r); return r; });
    return started.current;
  }, []);

  const value = useMemo(() => ({ ...state, ensureLocation }), [state, ensureLocation]);
  return <LocationContext.Provider value={value}>{children}</LocationContext.Provider>;
}

export function useLocationCtx(): Ctx {
  const ctx = useContext(LocationContext);
  if (!ctx) throw new Error('LocationProvider missing');
  return ctx;
}
