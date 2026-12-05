import { describe, expect, it } from 'vitest';
import { readEventStream } from './client';
import { adaptLivePlan, adaptLiveSite, choosePlace, liveSitesPath, LiveTurn, travelText, turnText } from './live';
import type { Plan, TurnRequest } from './types';

// Payloads recorded from the real backend (python -m foodpath.app.local).
const senior = {
  site_id: 'demo-002', name: 'Brookfield Senior Meals', categories: ['Food Assistance'], counties: ['MAPLE'], city: 'Brookfield', zipcode: '99001',
  windows: [['tue', 660, 780], ['thu', 660, 780]], intake_methods: ['call', 'walk_in'], document_requirements: ['photo_id'], eligibility: ['senior'],
  address: '22 Elm Ave', phone: '555-0102', lat: null, lon: null, source: 'fictional demo data', updated_at: '2026-10-01',
};
const pantry = { ...senior, site_id: 'demo-001', name: 'Maple Street Community Pantry', windows: [['mon', 540, 1020]], intake_methods: ['walk_in'], document_requirements: [], eligibility: [], address: '100 Maple St' };
const empty = { service_categories: ['Food Assistance'], schedule: {}, counties: [], cities: [], zipcodes: [], intake_methods: [], available_documents: [], eligibility: [] };
const planRaw = (site: unknown = senior) => ({ items: [{ need_id: 'need-1', category: 'Food Assistance', site, program: empty, note: '' }], message: 'Here is what I found for you.', site_data_version: 'demo-1', complete: true });

const THURSDAY = '2026-10-15T11:30:00-04:00', WEDNESDAY = '2026-10-14T11:30:00-04:00';
const request = (over: Partial<TurnRequest> = {}): TurnRequest => ({
  history: [], turn: { role: 'user', kind: 'message', text: 'hi' }, location: { lat: 0, lng: 0 }, locale: 'en', client_time: THURSDAY, ...over,
});

function stream(text: string) {
  return new Response(text, { headers: { 'content-type': 'text/event-stream' } });
}

describe('site mapping', () => {
  it('works out hours and open-now from windows', () => {
    const s = adaptLiveSite(senior, THURSDAY);
    expect(s).toMatchObject({ id: 'demo-002', address: '22 Elm Ave, Brookfield, IN 99001', hours_today: '11:00 AM – 1:00 PM', open_now: true, service_type: 'hot_meal', county: 'MAPLE' });
    expect(s.lat).toBeUndefined();
    expect(adaptLiveSite(senior, WEDNESDAY)).toMatchObject({ hours_today: 'Closed today · Tue, Thu', open_now: false });
    expect(adaptLiveSite({ ...senior, windows: [['thu', 0, 1440]] }, THURSDAY).hours_today).toBe('Open 24 hours');
    expect(adaptLiveSite({ ...senior, windows: [] }, THURSDAY)).toMatchObject({ hours_today: undefined, open_now: undefined });
  });
  it('turns filters into backend query params', () => {
    expect(liveSitesPath('week', 'all')).toBe('/api/sites?limit=20');
    expect(liveSitesPath('today', 'meals', 'MAPLE', THURSDAY)).toBe('/api/sites?limit=20&day=thu&category=Food+Assistance&county=MAPLE');
    expect(liveSitesPath('now', 'all', undefined, THURSDAY)).toBe('/api/sites?limit=20&day=thu&time=11%3A30');
    expect(liveSitesPath('today', 'meals', 'MAPLE', THURSDAY, { lat: 41.676, lon: -86.252 }))
      .toBe('/api/sites?limit=20&day=thu&category=Food+Assistance&lat=41.676&lon=-86.252');     // nearest: no county
  });
});

describe('plan mapping', () => {
  it('maps the first site to Go and raises the real checks', () => {
    const p = adaptLivePlan(planRaw(), request({ client_time: WEDNESDAY, history: [{ role: 'assistant', question_id: 'q1' }, { role: 'assistant' }] }), 'plan-1');
    expect(p.go.site?.name).toBe('Brookfield Senior Meals');
    expect(p.prepare).toMatchObject({ documents: ['Photo ID'], eligibility: 'seniors', none_listed: false });
    expect(p.questions_asked).toBe(1);
    expect(p.unresolved.map((u) => u.id)).toEqual(['not_today_demo-002', 'eligibility_demo-002']);
    expect(p.unresolved[0]).toMatchObject({ phone: '555-0102', section: 'go', source: { name: 'fictional demo data' } });
    expect(p.changes).toBeUndefined();
  });
  it('keeps every need: extra sites and needs with no match', () => {
    const raw = { ...planRaw(), complete: false, items: [
      { need_id: 'n1', category: 'Food Assistance', site: pantry, program: empty, note: '' },
      { need_id: 'n2', category: 'Housing and Shelter', site: { ...senior, site_id: 's2', name: 'Shelter' }, program: empty, note: 'Family rooms' },
      { need_id: 'n3', category: 'Transportation', site: null, program: empty, note: '' },
    ] };
    const p = adaptLivePlan(raw, request(), 'plan-2');
    expect(p.also).toMatchObject([{ category: 'Housing and Shelter', note: 'Family rooms' }]);
    expect(p.alternatives.map((s) => s.fit)).toEqual(['in_plan', 'in_plan']);
    expect(p.unresolved.find((u) => u.id === 'missing_n3')).toMatchObject({ section: 'other' });
  });
  it('survives a plan with no site at all', () => {
    const p = adaptLivePlan({ items: [{ need_id: 'n', category: 'Food Assistance', site: null, program: empty }] }, request(), 'p');
    expect(p.go.site).toBeUndefined();
    expect(p.unresolved).toHaveLength(1);
  });
  it('treats eligibility and health categories as sensitive', () => {
    const raw = { ...planRaw(pantry), items: [{ need_id: 'n', category: 'Mental Health Care', site: pantry, program: { ...empty, eligibility: ['pregnant'], available_documents: ['photo_id'] } }] };
    const needs = adaptLivePlan(raw, request(), 'p').needs;
    expect(needs.map((n) => [n.label, n.sensitive])).toEqual([['Mental Health Care', true], ['Photo ID', false], ['Pregnant people', true]]);
  });
  it('says what changed, and is honest when the place did not', () => {
    const before = adaptLivePlan(planRaw(), request(), 'p1');
    const feedback = { role: 'user' as const, kind: 'feedback' as const, feedback: { site_id: 'demo-002', reason: 'closed' as const } };
    const moved = adaptLivePlan(planRaw(pantry), request({ turn: feedback }), 'p2', before);
    expect(moved.changes).toEqual(['Switched to Maple Street Community Pantry: Brookfield Senior Meals is closed']);
    const same = adaptLivePlan(planRaw(), request({ turn: feedback }), 'p3', before);
    expect(same.changes?.[0]).toMatch(/couldn't find another match/);
  });
});

describe('turn text', () => {
  const previous = { go: { site: { name: 'Pantry' } } } as Plan;
  it('sends what the engine understands', () => {
    expect(turnText({ turn: { role: 'user', kind: 'skip', question_id: 'q' } })).toBe('No preference');
    expect(turnText({ turn: { role: 'user', kind: 'message', text: 'Maple County' } })).toBe('Maple County');
    expect(turnText({ turn: { role: 'user', kind: 'feedback', feedback: { site_id: 'x', reason: 'closed' } } }, previous)).toBe('Pantry is closed. Please suggest a different place.');
    expect(turnText({ turn: { role: 'user', kind: 'feedback', feedback: { site_id: 'x', reason: 'other', note: 'long line' } } }, previous)).toContain('long line');
  });
});

describe('LiveTurn over the real SSE stream', () => {
  const run = async (body: string, req = request()) => {
    const live = new LiveTurn(req);
    const statuses: string[] = [];
    await readEventStream(stream(body), (e, d) => live.onEvent(e, JSON.parse(d), (s) => statuses.push(s)));
    return { out: live.result(), statuses, live };
  };
  const session = 'event: session\ndata: {"type":"session","session_id":"c1ff604c86c3fc81880404ea8a6d966d","trace_id":"a1be075e9d0f2f83"}\n\n';

  it('a question: keeps session_id as the record, skips keep-alive comments', async () => {
    const { out, statuses } = await run(`${session}event: status\ndata: {"stage":"intake","text":"Reading your message…","type":"status"}\n\n: keep-alive\n\nevent: question\ndata: {"text":"Where?","reason":"So I only suggest places that fit.","fields":["location"],"qid":"*:group0:0","type":"question"}\n\n`);
    expect(statuses).toEqual(['Reading your message…']);
    if (!('response' in out) || out.response.type !== 'question') throw new Error('expected a question');
    expect(out.response.record).toBe('c1ff604c86c3fc81880404ea8a6d966d');
    expect(out.response.question).toMatchObject({ id: '*:group0:0', short_label: 'Location', why: 'So I only suggest places that fit.', skippable: true, options: [] });
    expect(out.response.meta.request_id).toBe('a1be075e9d0f2f83');
  });
  it('a nutrition answer: text and sources, the waiting search question shown as resume', async () => {
    const ans = { type: 'answer', text: 'Bruschetta is not a good fit for high blood pressure.\n\nThis is general nutrition information, not medical advice.',
      sources: [{ name: 'USDA FNDDS', url: 'https://example.org' }], follow_ups: [{ text: 'Back to finding help: Where?' }], question_type: 'suitability', verdict: 'not_recommended' };
    const { out } = await run(`${session}event: answer\ndata: ${JSON.stringify(ans)}\n\n`);
    if (!('response' in out) || out.response.type !== 'answer') throw new Error('expected an answer');
    expect(out.response.answer).toEqual({ text: ans.text, sources: [{ name: 'USDA FNDDS', url: 'https://example.org' }], resume: 'Back to finding help: Where?' });
  });
  it('which food: options become buttons, no skip', async () => {
    const q = { type: 'question', text: 'Which one do you mean? 1. Vegetarian chili. 2. Chili con carne.', reason: 'So I check the right food.', fields: [],
      qid: 'nutrition_food', options: [{ id: '1', label: 'Vegetarian chili' }, { id: '2', label: 'Chili con carne' }] };
    const { out } = await run(`${session}event: question\ndata: ${JSON.stringify(q)}\n\n`);
    if (!('response' in out) || out.response.type !== 'question') throw new Error('expected a question');
    expect(out.response.question).toMatchObject({ id: 'nutrition_food', text: 'Which one do you mean?', skippable: false,
      options: [{ id: '1', label: 'Vegetarian chili' }, { id: '2', label: 'Chili con carne' }] });
  });
  it('a plan', async () => {
    const { out } = await run(`${session}event: plan\ndata: ${JSON.stringify({ type: 'plan', plan: planRaw() })}\n\n`);
    if (!('response' in out) || out.response.type !== 'plan') throw new Error('expected a plan');
    expect(out.response.message).toBe('Here is what I found for you.');
    expect(out.response.plan.id).toBe('plan-a1be075e9d0f2f83');
  });
  it('no site for any need: the backend reason, not a plan', async () => {
    const raw = { items: [{ need_id: 'n', category: 'Food Assistance', site: null, program: empty, note: 'No place matched these requirements.' }], message: 'I could not find a place that matches all of your requirements.', site_data_version: 'demo-1', complete: false };
    const { out } = await run(`${session}event: plan\ndata: ${JSON.stringify({ type: 'plan', plan: raw })}\n\n`);
    if (!('response' in out) || out.response.type !== 'no_plan') throw new Error('expected no_plan');
    expect(out.response.reason).toBe('I could not find a place that matches all of your requirements.');
    expect(out.response.details).toEqual(['Food Assistance: No place matched these requirements.']);
  });
  it('some needs matched: still a plan', async () => {
    const raw = { ...planRaw(pantry), complete: false, items: [...planRaw(pantry).items, { need_id: 'n2', category: 'Transportation', site: null, program: empty, note: 'x' }] };
    const { out } = await run(`${session}event: plan\ndata: ${JSON.stringify({ type: 'plan', plan: raw })}\n\n`);
    expect('response' in out && out.response.type).toBe('plan');
  });
  it('a plan with no items is a failed turn', async () => {
    const { out } = await run(`${session}event: plan\ndata: {"type":"plan","plan":{"items":[]}}\n\n`);
    expect(out).toEqual({ error: { code: 'BAD_RESPONSE' } });
  });
  it('an error event, and a stream that ends early', async () => {
    const { out } = await run(`${session}event: error\ndata: {"type":"error","code":"model_unavailable","message":"Busy."}\n\n`);
    expect(out).toEqual({ error: { code: 'model_unavailable', message: 'Busy.' } });
    expect((await run(session)).out).toEqual({ error: { code: 'BAD_RESPONSE' } });
  });
  it('sends session_id back only when it is one', () => {
    expect(new LiveTurn(request({ record: 'c1ff604c86c3fc81880404ea8a6d966d' })).body()).toEqual({ session_id: 'c1ff604c86c3fc81880404ea8a6d966d', text: 'hi' , ask_start: true });
    expect(new LiveTurn(request({ record: 'junk' })).body()).toEqual({ text: 'hi' , ask_start: true });
    const sid = 'c1ff604c86c3fc81880404ea8a6d966d';
    expect(new LiveTurn(request({ record: sid, turn: { role: 'user', kind: 'message', text: 'Cedar County', rewind_to: 1 } })).body())
      .toEqual({ session_id: sid, text: 'Cedar County', rewind_to: 1 , ask_start: true });                // editing an earlier message
    expect(new LiveTurn(request({ record: sid, turn: { role: 'user', kind: 'message', text: 'Cedar County', edit_index: 2 } })).body())
      .toEqual({ session_id: sid, text: 'Cedar County', edit_index: 2 , ask_start: true });               // correcting it in place
    expect(new LiveTurn(request({ turn: { role: 'user', kind: 'message', text: 'x', rewind_to: 0 } })).body()).toEqual({ text: 'x' , ask_start: true });
    expect(new LiveTurn(request({ turn: { role: 'user', kind: 'message', text: 'x', visit_date: '2027-01-12' } })).body())
      .toEqual({ text: 'x', visit_date: '2027-01-12', ask_start: true });                                   // the day picked in the calendar
  });
  it('reassembles events split across chunks', async () => {
    const bytes = new TextEncoder().encode(session);
    const body = new ReadableStream({ start(c) { c.enqueue(bytes.slice(0, 20)); c.enqueue(bytes.slice(20)); c.close(); } });
    const seen: string[] = [];
    await readEventStream(new Response(body), (e) => seen.push(e));
    expect(seen).toEqual(['session']);
  });
});

describe('map links', () => {
  it('give the state and ZIP, so a bare city name cannot match another state', async () => {
    const { siteAddress } = await import('./live');
    const { directionsUrl } = await import('../lib/geo');
    expect(siteAddress({ name: 'Food Distribution', city: 'South Bend', zipcode: '46601' })).toBe('South Bend, IN 46601');
    expect(siteAddress({ address: '22 Elm Ave', city: 'Brookfield', zipcode: '99001' })).toBe('22 Elm Ave, Brookfield, IN 99001');
    expect(siteAddress({})).toBeUndefined();
    const url = directionsUrl({ name: 'Food Distribution', address: 'South Bend, IN 46601' }, 'walking');
    expect(decodeURIComponent(url)).toContain('destination=Food Distribution, South Bend, Indiana 46601');
    // a plan saved in the browser before addresses had a state: Indiana is still named
    expect(decodeURIComponent(directionsUrl({ name: 'Food Distribution', address: 'South Bend' }, 'walking')))
      .toContain('destination=Food Distribution, South Bend, Indiana&');
    expect(decodeURIComponent(directionsUrl({ name: 'Food Distribution', city: 'South Bend', zipcode: '46617' }, 'walking')))
      .toContain('destination=Food Distribution, South Bend, Indiana 46617&');
    expect(directionsUrl({ name: 'X', lat: 41.68, lng: -86.25 }, 'walking')).toContain('destination=41.68,-86.25');
  });

  it('start from the location the person gave, not the device position', async () => {
    const { originOf } = await import('./live');
    const { directionsUrl } = await import('../lib/geo');
    const site = { name: 'Food Distribution', city: 'South Bend', zipcode: '46617' };
    expect(decodeURIComponent(directionsUrl(site, 'walking', 'Holy Cross Dr, Notre Dame, IN 46556')))
      .toContain('origin=Holy Cross Dr, Notre Dame, IN 46556&');
    expect(decodeURIComponent(directionsUrl(site, 'walking', 'Notre Dame'))).toContain('origin=Notre Dame, Indiana&');
    expect(directionsUrl(site, 'walking')).not.toContain('origin=');                // nothing known: Maps decides
    expect(originOf({ zipcodes: ['46556'], cities: ['SOUTH BEND'] })).toBe('46556');
    expect(originOf({ cities: ['SOUTH BEND'] })).toBe('South Bend');
    expect(originOf({ counties: ['ST. JOSEPH'] })).toBe('St. Joseph County');
    expect(originOf({})).toBeUndefined();
  });
});


describe('site coordinates', () => {
  const base = { site_id: 's', name: 'Food Pantry', categories: ['Food Assistance'], city: 'South Bend', zipcode: '46613', address: '1412 Carroll Street' };
  it('keep the place itself as the directions target, and drop an area centre', () => {
    expect(adaptLiveSite({ ...base, lat: 41.659826, lon: -86.245894, geo_precision: 'site' })).toMatchObject({ lat: 41.659826, lng: -86.245894 });
    const rough = adaptLiveSite({ ...base, lat: 41.66, lon: -86.24, geo_precision: 'zip' });
    expect(rough.lat).toBeUndefined();
    expect(rough.address).toBe('1412 Carroll Street, South Bend, IN 46613');
  });
});

describe('what a place hands out', () => {
  it('is kept when the place publishes it, and absent otherwise', () => {
    const site = adaptLiveSite({ site_id: 'lf', name: 'Little Flower', categories: ['Food Assistance'], foods: ['cereal', 'soup'],
      food_format: 'client choice' });
    expect(site).toMatchObject({ foods: ['cereal', 'soup'], food_format: 'client choice' });
    expect(adaptLiveSite({ site_id: 'x', name: 'X', categories: [] }).foods).toBeUndefined();
  });
});

describe('travel text', () => {
  it('names the quickest way and the effort', () => {
    expect(travelText({ walk_min: 14 })).toEqual({ text: '14 min walk', transit: false, by: 'walking' });
    expect(travelText({ walk_min: 209 }).text).toBe('3 h 29 min walk');
    expect(travelText({ walk_min: 14, source: 'google' }).text).toBe('14 min walk · Google Maps');   // Google's credit
    // a long walk always comes with a bus time: the next day with a bus, else an estimate (not used as the trip)
    expect(travelText({ walk_min: 59, transit_min: 22, transit_day: 'Monday', routes: ['4'] })).toEqual(
      { text: '59 min walk · no bus that day; 22 min by bus on Monday (Route 4)', transit: false, by: 'walking' });
    expect(travelText({ walk_min: 606, transit_min: 140, transit_estimated: true }).text)
      .toBe('10 h 6 min walk · no bus route found; about 2 h 20 min by bus if one runs there');
    expect(travelText({ walk_min: 25, transit_min: 40, transit_estimated: true }).text).toBe('25 min walk');
    expect(travelText({ walk_min: 45, transit_min: 25, transfers: 1, walk_min_in_transit: 6, routes: ['7', '3'] }))
      .toEqual({ text: '25 min by bus · Routes 7, 3 · 1 transfer · 6 min walking', transit: true, by: 'transit' });
    // the person can drive or bike: the fastest way they can use, with its directions mode
    expect(travelText({ walk_min: 45, transit_min: 25, drive_min: 9, modes: ['drive'] })).toEqual({ text: '9 min by car', transit: false, by: 'driving' });
    expect(travelText({ walk_min: 12, bike_min: 5, modes: ['walk', 'bike'] }).text).toBe('5 min by bike');
    expect(travelText({ walk_min: 45, transit_min: 25, drive_min: 9 }).text).toContain('by bus');   // car not allowed
    expect(travelText({ walk_min: 60, transit_min: 30, estimated: true }).text).toBe('About 30 min by bus · if a bus runs there');
  });
});

describe('choosing another place', () => {
  const req = { turn: { role: 'user' as const, kind: 'message' as const, text: 'x' }, client_time: '2026-11-07T10:00:00-05:00', history: [] };
  const site = (id: string, extra: Record<string, unknown>) => ({ site_id: id, name: id, categories: ['Food Assistance'], city: 'South Bend',
    zipcode: '46601', windows: [['sat', 540, 720]], ...extra });
  const raw = { items: [{ need_id: 'need-1', category: 'Food Assistance', program: { eligibility: [] }, site: site('A', {}),
    travel: { walk_min: 7 }, options: [
      { site: site('B', { document_requirements: ['photo_id'], eligibility: ['senior'] }), travel: { walk_min: 30, transit_min: 18 } }] }] };
  it('lists each choice with what it asks for, and swaps the plan to the one picked', () => {
    const plan = adaptLivePlan(raw, req, 'p1');
    expect(plan.choices?.map((c) => [c.site.id, c.documents, c.eligibility])).toEqual([['A', [], undefined], ['B', ['Photo ID'], 'seniors']]);
    const picked = choosePlace(plan, 'B');
    expect(picked.go.site?.id).toBe('B');
    expect(picked.prepare.documents).toEqual(['Photo ID']);
    expect(picked.travel).toMatchObject({ mode: 'transit', summary: '18 min by bus · no transfers' });
    expect(picked.unresolved.some((u) => u.id === 'eligibility_B')).toBe(true);
    expect(choosePlace(picked, 'A').go.site?.id).toBe('A');
  });
  it('shows how each place takes people in as tags to pick by', () => {
    const tagged = { items: [{ ...raw.items[0], site: site('A', { intake_methods: ['call', 'walk_in'] }),
      options: [{ site: site('B', { intake_methods: ['appointment'] }), travel: { walk_min: 30, drive_min: 6, modes: ['drive'] } }] }] };
    const plan = adaptLivePlan(tagged, req, 'p2');
    expect(plan.choices?.map((c) => c.site.intake)).toEqual([['walk_in', 'call'], ['appointment']]);
    expect(plan.prepare.appointment).toBe('Walk in · Call first');
    expect(choosePlace(plan, 'B').travel).toMatchObject({ mode: 'driving', summary: '6 min by car' });
  });
});
