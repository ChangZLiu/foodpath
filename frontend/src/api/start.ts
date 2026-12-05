/** The starting point: `POST /api/location` turns typed text or the phone's coordinates into an exact Indiana place
 *  (no AI involved). The search is centred on it and directions start from it. */
import { request } from './client';

export interface StartPoint {
  lat: number; lon: number;
  /** "227 W Jefferson Blvd, South Bend, IN 46601", "Your current location (ZIP 46556)", "ZIP 46617, Indiana", … */
  label: string;
  precision: 'gps' | 'address' | 'zip' | 'town' | 'county';
  zipcode: string; county: string;
  /** What a map link uses: coordinates for a phone location, the matched address otherwise. */
  map_query: string;
}

const asStart = (raw: unknown): StartPoint => {
  const r = raw as Record<string, unknown>;
  const lat = Number(r.lat), lon = Number(r.lon);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) throw new Error('no point');
  return { lat, lon, label: String(r.label ?? ''), precision: (r.precision as StartPoint['precision']) ?? 'address',
    zipcode: String(r.zipcode ?? ''), county: String(r.county ?? ''), map_query: String(r.map_query || `${lat},${lon}`) };
};

const post = (body: object) => request('/api/location', { method: 'POST', body: JSON.stringify(body) }, asStart);
export const resolveTyped = (text: string) => post({ text });
export const resolvePhone = (lat: number, lon: number) => post({ lat, lon });

/** The body field `/api/turn` takes: the server re-derives the ZIP code and search area from the point. */
export const originBody = (s: StartPoint) => ({ lat: s.lat, lon: s.lon, label: s.label, precision: s.precision, map_query: s.map_query });

export const mapSearchUrl = (s: StartPoint) => `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(s.map_query)}`;
