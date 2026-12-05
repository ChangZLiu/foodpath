import type { LatLng } from '../api/types';

export const DEMO_CENTER: LatLng = { lat: 39.7684, lng: -86.1581 }; // Monument Circle
export const DEMO_CITY = 'Indianapolis';
/** State of the site data (the Indiana 211 index). The data has city and ZIP but no state or street address, and a
 *  bare "South Bend" sent directions to South Bend, Washington. */
export const SITES_STATE = 'IN';
export const SITES_STATE_NAME = 'Indiana';
export const DEMO_RADIUS_KM = 50;
export const ACCESS_CODE: string = import.meta.env.VITE_ACCESS_CODE ?? '';
export const STICKY_PARAMS = ['scenario', 'fail', 'fast', 'inspect', 'stream', 'now'];
