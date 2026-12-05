import type { Site } from '../../api/types';

export interface MockSite extends Omit<Site, 'distance_m' | 'hours_today' | 'open_now' | 'fit' | 'fit_reason' | 'lat' | 'lng'> {
  lat: number; lng: number;
  schedule: { days: number[]; open: string; close: string };   // days: 0 = Sunday
  hours_confirmed: boolean;
  requires_id: boolean;
  bus_route: string;
  documents: string[];
  appointment?: string;
  eligibility?: string;
  health_options?: boolean;
}

const daily = [0, 1, 2, 3, 4, 5, 6];

/** Fictional places. Phones are (317) 555-01xx. */
export const SITES: MockSite[] = [
  { id: 'circle_kitchen', name: 'Circle City Community Kitchen', address: '120 N Meridian St', phone: '(317) 555-0142',
    service_type: 'hot_meal', cost: 'free', lat: 39.7712, lng: -86.1572, schedule: { days: daily, open: '11:00', close: '13:00' },
    hours_confirmed: false, requires_id: false, bus_route: '8', documents: [], health_options: true,
    summary: 'Hot lunch · low-sugar and low-salt options listed' },
  { id: 'massave_lunch', name: 'Mass Ave Neighborhood Lunch', address: '640 Massachusetts Ave', phone: '(317) 555-0177',
    service_type: 'hot_meal', cost: 'free', lat: 39.7753, lng: -86.1492, schedule: { days: daily, open: '11:30', close: '13:30' },
    hours_confirmed: true, requires_id: false, bus_route: '17', documents: [], health_options: true,
    summary: 'Hot lunch · vegetable plate every day' },
  { id: 'downtown_evening', name: 'Downtown Evening Meal', address: '35 W Washington St', phone: '(317) 555-0118',
    service_type: 'hot_meal', cost: 'free', lat: 39.7672, lng: -86.1597, schedule: { days: daily, open: '17:00', close: '19:00' },
    hours_confirmed: true, requires_id: true, bus_route: '8', documents: ['Photo ID'],
    summary: 'Hot dinner · photo ID checked at the door' },
  { id: 'eastside_supper', name: 'Eastside Supper Table', address: '910 E Michigan St', phone: '(317) 555-0126',
    service_type: 'hot_meal', cost: 'free', lat: 39.7745, lng: -86.1436, schedule: { days: daily, open: '17:00', close: '19:30' },
    hours_confirmed: true, requires_id: false, bus_route: '10', documents: [], health_options: true,
    summary: 'Hot dinner · no ID needed' },
  { id: 'market_pantry', name: 'Market Street Food Pantry', address: '410 E Market St', phone: '(317) 555-0133',
    service_type: 'pantry', cost: 'free', lat: 39.7682, lng: -86.1502, schedule: { days: daily, open: '09:00', close: '19:00' },
    hours_confirmed: true, requires_id: true, bus_route: '3', documents: ['Photo ID', 'A bag or box for groceries'],
    eligibility: 'Once a week per household', summary: 'Groceries · fresh produce, eggs, beans' },
  { id: 'fountain_pantry', name: 'Fountain Square Pantry', address: '1105 Shelby St', phone: '(317) 555-0151',
    service_type: 'pantry', cost: 'free', lat: 39.7553, lng: -86.1418, schedule: { days: [1, 2, 3, 4, 5, 6], open: '10:00', close: '14:00' },
    hours_confirmed: true, requires_id: false, bus_route: '22', documents: ['A bag or box for groceries'],
    appointment: 'Call ahead for a diabetes-friendly box', summary: 'Groceries · diabetes-friendly box on request' },
  { id: 'city_market_bucks', name: 'City Market Fresh Bucks', address: '222 E Market St', phone: '(317) 555-0164',
    service_type: 'grocery_program', cost: 'low_cost', lat: 39.7686, lng: -86.1543, schedule: { days: [2, 4, 6], open: '09:00', close: '14:00' },
    hours_confirmed: true, requires_id: false, bus_route: '3', documents: ['SNAP (EBT) card'],
    summary: 'SNAP dollars count double on fruit and vegetables' },
  { id: 'canal_cafe', name: 'Canal Walk Community Café', address: '801 Canal Walk', phone: '(317) 555-0189',
    service_type: 'hot_meal', cost: 'low_cost', lat: 39.7834, lng: -86.1643, schedule: { days: [1, 2, 3, 4, 5], open: '07:00', close: '09:30' },
    hours_confirmed: true, requires_id: false, bus_route: '28', documents: [], summary: 'Breakfast · pay what you can' },
  { id: 'mobile_market', name: 'Southside Mobile Produce Market', address: '500 S Meridian St', phone: '(317) 555-0195',
    service_type: 'mobile', cost: 'free', lat: 39.7591, lng: -86.1593, schedule: { days: [4], open: '15:00', close: '17:00' },
    hours_confirmed: true, requires_id: false, bus_route: '8', documents: ['A bag'], summary: 'Free produce truck · Thursdays' },
];

export const siteById = (id: string) => SITES.find((s) => s.id === id);
