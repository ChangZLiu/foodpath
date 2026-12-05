import type { LatLng } from '../api/types';
import { SITES_STATE_NAME } from '../config/app';

export function distanceMeters(a: LatLng, b: LatLng): number {
  const rad = (d: number) => (d * Math.PI) / 180;
  const dLat = rad(b.lat - a.lat), dLng = rad(b.lng - a.lng);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(dLng / 2) ** 2;
  return 2 * 6371000 * Math.asin(Math.sqrt(h));
}

export const formatMiles = (meters: number) => `${(meters / 1609.34).toFixed(1)} mi`;

/** Text Maps can only resolve in the right state: the name, street when listed, city, then "Indiana" and the ZIP. Built
 *  from the parts each time, so plans saved in the browser before addresses carried a state still work (a bare
 *  "South Bend" went to South Bend, Washington). */
export function placeQuery(site: { address?: string; name: string; city?: string; zipcode?: string }): string {
  const where = site.address ?? site.city ?? '';
  const hasState = /\b(IN|Indiana)\b/.test(where);
  const zip = site.zipcode && !where.includes(site.zipcode) ? ` ${site.zipcode}` : '';
  return [site.name, where, hasState ? '' : `${SITES_STATE_NAME}${zip}`].filter(Boolean).join(', ').replace(/\bIN (\d{5})\b/, `${SITES_STATE_NAME} $1`);
}

/** "Notre Dame" -> "Notre Dame, Indiana"; text that already names the state is kept as it is. */
export function inState(text: string): string {
  if (/^-?\d+(\.\d+)?,\s*-?\d+(\.\d+)?$/.test(text)) return text;      // coordinates from the phone
  return /\b(IN|Indiana)\b/.test(text) ? text : `${text}, ${SITES_STATE_NAME}`;
}

/** Coordinates when the site has them, otherwise the place text. `origin` is where the person said they are; without it
 *  Maps starts from the device's own location (or a guess from its IP address). Opens the maps app on a phone. */
export function directionsUrl(site: { lat?: number; lng?: number; address?: string; name: string; city?: string; zipcode?: string },
  mode: 'walking' | 'transit' | 'bicycling' | 'driving', origin?: string): string {
  const destination = site.lat !== undefined && site.lng !== undefined ? `${site.lat},${site.lng}` : encodeURIComponent(placeQuery(site));
  const from = origin?.trim() ? `&origin=${encodeURIComponent(inState(origin.trim()))}` : '';
  return `https://www.google.com/maps/dir/?api=1${from}&destination=${destination}&travelmode=${mode}`;
}
