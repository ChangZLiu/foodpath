# FoodPath Frontend: Build Spec

This spec describes the FoodPath frontend as it is built today. An agent should be able to recreate the app from two
files:

| File | Source of truth for |
|---|---|
| **`design/index.html`** | **What it looks like.** A static gallery of every screen and state, written with the app's real Tailwind classes, ARIA attributes, icons and English copy. Open it in a browser to see it, or read the source to copy the markup |
| **`design.md`** (this file) | **How it works.** Stack, data model, API, state, behaviour rules, mock backend, privacy, tests |

**Frame ids.** Each state in the HTML is a `<figure class="g-frame" id="…" data-route data-state data-spec>`. This file
refers to frames as `#chat-question`, `#plan-full` and so on, and each frame's `data-spec` points back to the section
here. When the two disagree on visuals, the HTML wins; on behaviour, this file wins.

Where this file and `frontDesignV2.md` disagree, this file wins: it records what was actually built. The main
differences are a 3-step plan and no trade-off or "compare" boxes.

---

## 1. Product summary

FoodPath is a mobile-first PWA research prototype. It helps anyone facing food access barriers decide **what food to
look for, where to go, what to bring and how to get there today**.

The core loop:

1. The user types one sentence ("I need food today") or asks a nutrition question ("What does low sodium mean?").
2. The assistant either **answers** the question (with sources, and no plan) or asks only the **questions that change
   the plan**. Each question comes with a "Why I'm asking" line. The user can tap an option, type an answer, **Skip** or
   later **correct** an answer.
3. The assistant returns a **plan** made of 3 ordered steps (Get ready → Go → Get your food). Every unconfirmed fact is
   shown as an uncertainty box that says what is uncertain, what it means for the user, and an action (call, check the
   source, or answer in chat).
4. The user can **replan** ("It's closed", "Can't get there", "Something else is wrong"). The revised plan shows a
   "What changed" note.
5. The plan can be **printed, saved as PDF, or shared** as an action card. Health details are hidden by default.

The app has no accounts and no server-side storage. It runs entirely on **in-page mock data** until the backend exists,
and the backend is swapped in through one adapter file.

Demo city: **downtown Indianapolis**. Fallback location: Monument Circle (39.7684, -86.1581).

---

## 2. Tech stack

| Purpose | Choice (version) |
|---|---|
| Build | Vite 6, `@vitejs/plugin-react` 4, TypeScript ~5.6 (strict, `noUnusedLocals/Parameters`) |
| UI | React 18.3, React Router 6 (`BrowserRouter`) |
| Server state | TanStack Query 5 (`useMutation` for turns, `useQuery` for sites) |
| Styling | Tailwind CSS 3.4 + PostCSS + autoprefixer |
| Font | `@fontsource/atkinson-hyperlegible` 400 and 700 |
| Map | Leaflet 1.9 + react-leaflet 4, OpenStreetMap tiles, lazy-loaded route |
| Mocks | MSW 2. Handlers run **in-page through a `fetch` wrapper**, not through a service worker |
| i18n | i18next 23 + react-i18next 15 (en, es) |
| PWA | vite-plugin-pwa 0.21 (manual registration, prod only) |
| Types from backend | openapi-typescript 7 (`npm run gen:api`) |
| Tests | Vitest 3 + jsdom + Testing Library + `msw/node`; Playwright 1.64 + `@axe-core/playwright` |

Node 20+. The package is `"type": "module"` and named `foodpath`.

**Scripts:**
```json
"dev": "vite",
"build": "tsc -b && vite build",
"preview": "vite preview",
"test": "vitest run",
"typecheck": "tsc -b",
"gen:api": "openapi-typescript \"${VITE_API_BASE_URL:?set VITE_API_BASE_URL}/api/openapi.json\" -o src/api/generated/schema.d.ts",
"e2e": "playwright test"
```

---

## 3. File layout

```
design/index.html          STATIC VISUAL REFERENCE (not part of the build; see the table at the top)
index.html                 Vite entry: <div id="root">, loads /src/main.tsx; noindex meta, theme-color #1E6A4C
vite.config.ts             loopback dev server (127.0.0.1:5173, preview :4173), PWA plugin, vitest config
tailwind.config.js         design tokens (§9)
playwright.config.ts       Pixel 7 / chromium, builds then previews on :4173
deploy/nginx.conf          HTTPS + basic auth + SPA fallback sample
public/                    favicon.svg, robots.txt (Disallow: /), icons/icon-192.png, icons/icon-512.png
src/
  main.tsx                 fonts, i18n, css; installs mock fetch if mock mode; registers SW if PROD; renders <App/>
  App.tsx                  AccessGate > BrowserRouter > Providers > Routes; Shell layout; UrlSync; lazy MapPage
  i18n.ts                  i18next init; language persisted in sessionStorage 'fp_lang'; sets <html lang>
  config/app.ts            DEMO_CENTER, DEMO_CITY, DEMO_RADIUS_KM=50, ACCESS_CODE, STICKY_PARAMS
  api/
    types.ts               frontend data model (§6). Pages import only these
    adapters.ts            defensive raw → model mapping (only file that changes for the real backend)
    client.ts              fetch wrapper: timeout, SSE parsing, errors, location rounding, clientTime()
    index.ts               re-exports types + client
    generated/README.md    placeholder for schema.d.ts
  mocks/
    browser.ts             installMockFetch(): routes /api/* through MSW getResponse(handlers)
    handlers.ts            POST /api/turn, GET /api/sites; demo params (?fail, ?fast, ?stream, ?now)
    engine.ts              deterministic conversation engine: questions, knowledge answers, fact extraction
    planBuilder.ts         builds Plan + inspect record + opaque record state
    time.ts                clock parsing/formatting helpers
    data/sites.ts          9 fictional Indianapolis sites
    scenarios/index.ts     scenario A–E hints for ?scenario=
  state/
    session.tsx            SessionProvider: history, chat entries, record, plan, meta, inspect; turn mutation
    location.tsx           LocationProvider: geolocation with demo fallback
  pages/                   ChatPage, PlanPage, MapPage (default export, lazy), CardPage
  components/
    chat.tsx               Bubble, WhyChip, QuestionCard, AnsweredRow, SourceChips, AnswerBubble,
                           LoadingBubble, ErrorBubble, PlanReadyCard
    plan.tsx               formatDate, SourceLink, UncertaintyBox, ReplanActions, PlanStep
    SiteCard.tsx           FitBadge, SiteCard (forwardRef <li>)
    MapView.tsx            Leaflet map with numbered divIcon markers
    Header.tsx             BrandHeader (logo + long-press), LangButton, PageHeader (back)
    BottomNav.tsx          Chat / Plan / Map tabs
    Inspector.tsx          InspectorProvider, useInspectorLongPress, Inspector slide-over
    AccessGate.tsx         invite-code screen
    Banners.tsx            OfflineBanner, Disclaimer
    icons.tsx              inline SVG icons (Logo, Chat, Plan, Map, Send, Mic, Info, Alert, Check, Pencil,
                           Chevron, Back, Close, External, Phone, Book, Refresh, Walk, Bus, Cloud, Eat,
                           Prepare, Print, Share, Offline). Stroke icons, 24 viewBox, currentColor
  lib/
    card.ts                cardContent() / cardText(): action card + health filtering
    geo.ts                 distanceMeters (haversine), formatMiles, directionsUrl (Google Maps)
    errors.ts              errorMessage(err, t)
    useOnline.ts           useSyncExternalStore on online/offline
  locales/en.json, es.json  all UI strings (§12)
  styles/index.css         tailwind layers, focus ring, Leaflet marker CSS, print stylesheet
  test/                    setup.ts, server.ts, renderApp.tsx, flows.test.tsx
e2e/main-flow.spec.ts
```

---

## 4. Configuration

`.env` (all optional):

| Var | Default | Meaning |
|---|---|---|
| `VITE_API_MODE` | `mock` | `mock` = in-page MSW handlers; `live` = real backend |
| `VITE_API_BASE_URL` | empty | Backend origin in live mode (empty = same origin). Also used by `gen:api` |
| `VITE_ACCESS_CODE` | empty | Non-empty shows an invite-code gate. This is cosmetic only; real protection is nginx basic auth |

**Demo URL params** (mock mode). They are "sticky": `UrlSync` re-adds them to the URL after every in-app navigation.
`STICKY_PARAMS = ['scenario','fail','fast','inspect','stream','now']`

| Param | Effect |
|---|---|
| `?fast=1` | Remove mock latency (normally 1.5–3 s per turn and 0.4–1 s for sites) |
| `?now=2026-10-15T10:30` | Pin the mock clock. Sent as `client_time` in mock mode only |
| `?scenario=A..E` | Show that scenario's steps on the empty Chat screen |
| `?inspect=1` | Turn on the Inspector (also a long press of 800 ms on the logo) |
| `?stream=1` | The mock replies as `text/event-stream` with status events |
| `?fail=once` | The first turn returns 503 `{error:{code:'UNAVAILABLE',message:'FoodPath is busy right now. Please try again.'}}` |
| `?fail=timeout` | The turn waits 65 s, so the client's 60 s timeout fires |

---

## 5. App shell and routing

```
<AccessGate>                       // if ACCESS_CODE set and sessionStorage 'fp_access' !== '1'
  <BrowserRouter>
    <Providers>                    // QueryClient(retry 1, staleTime 60s) > LocationProvider > SessionProvider > InspectorProvider
      <Routes>
        <Route element={<Shell/>}>
          /chat  ChatPage
          /plan  PlanPage
          /map   MapPage   (React.lazy; keeps Leaflet out of the initial bundle)
          /card  CardPage
        </Route>
        *  → <Navigate to="/chat" + current search, replace>
```

**Shell** is a centred phone-width column: an outer `flex h-dvh justify-center bg-bg` wrapping an inner
`flex h-full w-full max-w-md flex-col` with a 1 px `#DCE0DA` outline shadow. It contains, top to bottom:
`UrlSync`, `Inspector` (a bar, only when it's on), `OfflineBanner`, `<Suspense><Outlet/></Suspense>` (each page renders
its own header and a scrolling `<main className="min-h-0 flex-1 overflow-y-auto">`), `Disclaimer`, `BottomNav`.

`Providers` and `AppRoutes` are exported separately so tests can wrap them in a `MemoryRouter`.

---

## 6. Data model (`src/api/types.ts`)

```ts
export type Locale = 'en' | 'es';
export type When = 'now' | 'today' | 'week';
export type SiteTypeFilter = 'meals' | 'groceries' | 'all';
export interface LatLng { lat: number; lng: number }

export type TurnKind = 'message' | 'option' | 'skip' | 'correction' | 'feedback';
export type FeedbackReason = 'closed' | 'unreachable' | 'other';

export interface Turn {
  role: 'user' | 'assistant';
  kind?: TurnKind;
  text?: string;
  question_id?: string;
  option_id?: string;
  feedback?: { site_id: string; reason: FeedbackReason; note?: string };
}

export interface Source { name: string; url?: string; updated_at?: string }

export interface Question {
  id: string; text: string; short_label: string;
  why?: string;                       // practical consequence, shown as "Why I'm asking"
  options: { id: string; label: string }[];
  allow_free_text: boolean; skippable: boolean;
}

export interface Answer { text: string; sources: Source[]; follow_ups?: string[] }

export interface Unresolved {
  id: string;
  section: 'eat' | 'go' | 'prepare' | 'travel' | 'other';
  kind: 'ask' | 'verify';
  text: string;                       // what is uncertain
  consequence: string;                // what it means for the user
  source?: Source;
  phone?: string;                     // verify → "Call"
  question_id?: string;               // ask → "Answer in chat"
}

export interface Site {
  id: string; name: string; address?: string; phone?: string;
  lat: number; lng: number; distance_m?: number;
  service_type: 'hot_meal' | 'pantry' | 'mobile' | 'grocery_program' | 'other';
  hours_today?: string; open_now?: boolean;
  cost?: 'free' | 'low_cost' | 'fee';
  summary?: string;
  fit?: 'in_plan' | 'unsure' | 'poor_fit'; fit_reason?: string;
}

export interface Need { id: string; label: string; status: 'stated' | 'assumed' | 'skipped'; sensitive: boolean }

export interface Plan {
  id: string;
  needs: Need[];
  eat: { title: string; reason?: string; avoid?: string };
  go: { site: Site; window?: string; why?: string };   // why: e.g. closer place ruled out for ID
  prepare: { documents: string[]; appointment?: string; eligibility?: string; none_listed: boolean };
  travel: { summary: string; mode: 'walking' | 'transit'; leave_by?: string; arrive_by?: string;
            weather_note?: string; sources?: Source[] };
  unresolved: Unresolved[];
  changes?: string[];                 // non-empty ⇒ revised plan
  alternatives: Site[];               // all sites with fit/fit_reason for the Map page
  questions_asked: number;
}

export interface TurnMeta { request_id: string; assistant_impl: string; prompt_version: string;
                            rules_version: string; latency_ms: number }

/** Readable shared record (only with inspect). Backend-defined; render defensively. */
export interface InspectRecord {
  needs?: { id: string; label: string; status: string; how?: string }[];
  evidence?: { fact: string; source?: Source }[];
  unresolved?: { id: string; kind: string; text: string; consequence?: string }[];
  plan_id?: string;
  last_changes?: string[];
  [k: string]: unknown;
}

export type TurnBody =
  | { type: 'question'; message?: string; question: Question }
  | { type: 'answer'; answer: Answer }
  | { type: 'plan'; message?: string; plan: Plan };

export type TurnResponse = { record: string; meta: TurnMeta; inspect?: InspectRecord } & TurnBody;

export interface TurnRequest {
  history: Turn[]; turn: Turn; record?: string;
  location: LatLng; locale: Locale; client_time: string; inspect?: boolean;
}
```

---

## 7. API layer

### 7.1 Endpoints
| Endpoint | Body / query | Response |
|---|---|---|
| `POST /api/turn` | `TurnRequest` (JSON). Header `Accept: text/event-stream, application/json` | `TurnResponse` JSON, **or** SSE: `event: status` `data:{"text":...}` repeated, then `event: result` `data:<TurnResponse>`; `event: error` `data:{error}` |
| `GET /api/sites?lat&lng&when&type` | `when`=now/today/week, `type`=meals/groceries/all | `{ sites: Site[] }` sorted by distance |

Errors use the shape `{ "error": { "code", "message" } }`. The server is stateless: it returns `record`, an opaque
signed string, and the client sends it back unchanged on the next turn.

### 7.2 `client.ts`
- `API_MODE` is `'live'` only when `VITE_API_MODE === 'live'`; otherwise `'mock'`. In live mode `BASE_URL` is the env
  value with any trailing slash removed.
- `roundLocation()` rounds lat/lng to **3 decimals**. It is applied to every outgoing location.
- `request(path, init, adapt, onStatus?)`:
  - Uses an `AbortController` with a **60 s timeout** and sets `Content-Type: application/json`.
  - If `fetch` throws, it raises `ApiError('TIMEOUT')` when the request was aborted, otherwise `ApiError('NETWORK')`.
  - If the response is OK and its content-type includes `text/event-stream`, it parses it with `readEventStream`
    (blocks separated by blank lines; `event:` and `data:` lines; multiple data lines are joined with `\n`; the stream
    ending without a result raises `BAD_RESPONSE`).
  - Otherwise it parses JSON. A non-OK status raises `ApiError(body.error.code ?? 'HTTP_<status>', body.error.message)`.
  - If the adapter throws, it raises `ApiError('BAD_RESPONSE')`.
- `postTurn(req, onStatus)` and `getSites(location, when, type)`.
- `clientTime()` returns local ISO 8601 with the offset, e.g. `2026-10-15T10:50:00-04:00`.
- `class ApiError extends Error { code: string }`.

### 7.3 `adapters.ts` (defensive mapping)
Small helpers: `str` (a non-empty string, else undefined), `num` (a finite number), `arr`, `strs`,
`oneOf(v, allowed, fallback)`.
- `adaptSite`: unknown `service_type` becomes `other`. `cost` and `fit` are kept only if valid. `open_now` is kept only
  if it is a boolean.
- `adaptQuestion`: `short_label` falls back to `text`. Options without a label are dropped and option `id` falls back to
  the label. `allow_free_text` and `skippable` default to **true** unless they are explicitly `false`.
- `adaptUnresolved`: entries with no text are dropped. `kind` falls back to `verify`, `section` to `other`, `id` to `u<i>`.
- `adaptNeed`: **`sensitive: raw.sensitive !== false`**, so unknown sensitivity is treated as sensitive.
- `adaptPlan`: `none_listed` defaults to "no documents, no appointment and no eligibility". `travel.mode` is `transit`
  only if it says so, otherwise `walking`. `questions_asked` defaults to 0.
- `adaptTurnResponse`: switches on `type` (question, answer or plan, each with its payload) and **throws** on anything
  else. `inspect` is kept only if it is an object.
- `adaptSites(raw)` maps `raw.sites`.

---

## 8. State

### 8.1 Session (`state/session.tsx`)
State lives in memory and is mirrored to **`sessionStorage['fp_session']`** on every change. It never uses
localStorage.

```ts
type Entry =                                     // what Chat renders (separate from API history)
  | { id; type: 'user'; text }
  | { id; type: 'question'; question; answer?: { text; skipped?; corrected? } }
  | { id; type: 'answer'; answer }
  | { id; type: 'plan'; message?; revised: boolean; changes: string[];
      summary: { title; site; distance_m?; questions_asked } };

interface Stored { history: Turn[]; entries: Entry[]; record?; plan?; meta?; inspect?; inspectOn: boolean }
```
`inspectOn` is initialised from `?inspect=1` or from the stored value.

The context exposes: `...Stored`, `openQuestion` (the last entry, if it is an unanswered question), `sendMessage(text)`,
`answerOption(q, o)`, `skip(q)`, `correct(q, o)`, `feedback(siteId, reason, label, note?) → Promise<type|undefined>`,
`retry()`, `startOver()`, `setInspectOn(on)`, `status: 'idle'|'pending'|'error'`, `error`, and `progress` (the
streamed status text).

Turn mechanics:
- `submit(turn, display)` does nothing while a turn is pending. Otherwise it records
  `{history, turn, record, epoch}` as `last`, applies `display(entries)` optimistically, and calls `mutateAsync`.
- The mutation calls `ensureLocation()`, then
  `postTurn({history, turn, record, location, locale: currentLocale(), client_time: (mock && ?now) || clientTime(), inspect?: true})`.
- On success the response is ignored if `epoch` changed (Start over was pressed in the meantime). Otherwise it appends
  `[turn, assistantTurn]` to `history` and appends one entry. The assistant turn carries `question_id` for questions, so
  the engine can tell which question is pending. The new state keeps `record` (falling back to the previous one), sets
  `plan` when the response is a plan, and stores `meta` and `inspect`.
- What each action sends:

| Action | Turn sent | Optimistic display |
|---|---|---|
| `sendMessage(t)` | `{kind:'message', text}` | If a question is open, mark it answered with the text; otherwise add a user bubble |
| `answerOption(q, o)` | `{kind:'option', question_id, option_id, text: label}` | Mark the question answered |
| `skip(q)` | `{kind:'skip', question_id}` | Mark it answered with `skipped: true` |
| `correct(q, o)` | `{kind:'correction', question_id, option_id, text}` | Update the **latest** entry for that question with `corrected: true` |
| `feedback(siteId, reason, label, note?)` | `{kind:'feedback', text: note\|\|label, feedback:{site_id, reason, note?}}` | Add a user bubble `label` or `label: note` |

- `retry()` resends `last` with the current epoch. `startOver()` bumps the epoch, resets the mutation, and clears
  everything except `inspectOn`.

### 8.2 Location (`state/location.tsx`)
`source` is one of `'pending' | 'device' | 'fallback' | 'far'`. `ensureLocation()` is memoised, so it runs once and
never rejects. It calls `getCurrentPosition` with `{enableHighAccuracy:false, timeout:8000, maximumAge:600000}` and
rounds the result to 3 decimals. If the position is more than 50 km from `DEMO_CENTER` it returns
`{DEMO_CENTER, 'far'}`. On error, or when geolocation is unavailable, it returns `{DEMO_CENTER, 'fallback'}`.

---

## 9. Design system

The **`#tokens`** and **`#components`** sections of `design/index.html` show every token, icon and shared component.
Its `tailwind.config` script and `<style type="text/tailwindcss">` block are exact copies of `tailwind.config.js` and
`src/styles/index.css`, so copy those two files from it.

Rules the HTML can't show on its own:
- `info` / `info-soft` is **reserved for uncertainty**: Why chips, UncertaintyBox, the check banner and "Unsure". Don't
  use it for anything else.
- `warn` is only for "Try to limit" and the gate error.
- Every control is at least 44 px (`min-h-tap` / `min-w-tap`), and primary CTAs are `min-h-[52px]`.
- Selection is never shown by colour alone. Add a check icon, `aria-pressed` or a bold weight.
- Atkinson Hyperlegible 400 and 700 only, with a base size of 17 px.
- Print hides `.no-print` and `.leaflet-container`. In the app, the print CSS also resets `#root *` to auto height,
  visible overflow and no shadow.

---

## 10. Screens

**The visual source of truth for every screen is `design/index.html`.** Each state is a frame,
`<figure class="g-frame" id="…">`, whose markup is the real component's markup: the same Tailwind classes, ARIA and
English copy. Port it to JSX (`class` → `className`, `for` → `htmlFor`) and drive the repeated parts (options, steps,
sites, chips) from data. Ignore anything with a `g-` class or a `data-g` attribute; that is gallery scaffolding.
`<svg class="ic"><use href="#i-NAME"/></svg>` stands for `<NameIcon/>` from `icons.tsx`, and the sprite at the top of
the file has the exact paths.

The rest of this section covers only **behaviour**: what each frame does and when it is shown.

### 10.0 Shell
Frames show the Shell column. The `tpl-shell` template at the bottom of the HTML holds the Disclaimer and BottomNav.
- **BottomNav:** 3 tabs (Chat, Plan, Map). The active tab gets `font-bold text-primary`, `aria-current="page"` and an
  icon stroke of 2.5. `/card` has no tab.
- **BrandHeader** (Chat only):
  - Long-pressing the logo for 800 ms turns the Inspector on and opens it.
  - The logo's `onContextMenu` is prevented.
  - The language pill toggles en and es, and the active language is bold.
- **PageHeader** (Plan, Map, Card): Back calls `navigate(-1)`, or `navigate(backTo)` when the page was opened directly
  (`location.key === 'default'`). `backTo` is `/chat` for Plan, `/plan` (with a plan) or `/chat` for Map, and `/plan`
  for Card.

### 10.1 Chat `/chat`
| Frame | When |
|---|---|
| `#chat-empty` | No entries. Shows the heading, intro, AI note and 3 quick starts (each calls `sendMessage(label)`). The dashed scenario box appears only in mock mode with `?scenario=` |
| `#chat-question` | The last entry is an unanswered question (`openQuestion`). Tapping an option calls `answerOption`; Skip (only if `skippable`) calls `skip`; typed text answers the open question |
| `#chat-loading` | `status === 'pending'`. Input and options are disabled. Status text is the streamed `progress`, or rotates `chat.loading[]` every 4 s |
| `#chat-plan-ready` | A plan entry. Its card links to `/plan`. Only the **latest** plan card gets `border-2 border-primary`, "N questions asked" and Start over; older ones get `border border-border opacity-80` |
| `#chat-correct` | Pencil tapped (or reopened from Plan). Shows the question's options again; a pick calls `correct(q, o)`. The corrected row adds "(changed)" |
| `#chat-answer` | A knowledge answer: text, source chips and follow-up chips (each sends its text). No plan is made |
| `#chat-skip` | A skipped answer: blank 18 px space instead of ✓ and an italic muted "Skipped" |
| `#chat-error` | `status === 'error'`. ErrorBubble with `errorMessage(err)` and Try again (`retry()`). The hint line shows the mic placeholder for 2.5 s after the mic is tapped |
| `#chat-revised` | A plan entry with `changes`: "I updated your plan." plus a change list |

Rules:
- The pencil shows only when no turn is pending, no question is open, the entry is the latest one for that question,
  and the question has options.
- **Reopen:** when the page receives router state `{reopen: qid}` and that question was already answered, it puts the
  row in edit mode, then clears the state with `replace`.
- The page auto-scrolls to the end when the entry count or status changes. The log is
  `role="log" aria-live="polite"`.
- Send is disabled while the input is empty or a turn is pending.

### 10.2 Plan `/plan`
| Frame | When |
|---|---|
| `#plan-empty` | `!plan` |
| `#plan-full` | A plan exists (scenario A). The canonical layout, in order: summary hero → needs row → check banner → "Your steps" (3 PlanSteps) → ReplanActions → Save or share / Other places |
| `#plan-revised` | `plan.changes` is non-empty: the **What changed** section comes first. Also shows a step in the done state |
| `#plan-skip` | An assumed need (dashed chip) and an `ask` issue with "Answer in chat" |
| `#components` → *PlanStep 2 variant* | Transit (bus icon, "Bus N · about N min…") and `go.why` |

Rules:
- **Subtitle:** "Indianapolis · based on what you told me · N questions asked".
- **Step mapping for unresolved issues:** prepare → step 1, go and travel → step 2, eat → step 3. Each issue renders as
  an UncertaintyBox **inside** its step. `other` issues render as full boxes inside the check banner. The banner lists
  every non-`other` issue with a "Step N" button that scrolls to `#step-N`.
- **Step 1:** documents, appointment and eligibility, or "Nothing to bring. You're ready." (when `none_listed`) /
  "None listed". The weather note also lives here. Time pill: "Now".
- **Step 2:** time pill = `leave_by`. The Directions link uses `directionsUrl(site, travel.mode)` and opens in a new
  tab.
- **Step 3:** title, reason, and the warn box "Try to limit:" when `avoid` is set.
- **Mark done** toggles local state keyed by `${plan.id}:${n}`, so a revised plan starts with every step unticked.
- **Need chip tap** → `navigate('/chat', {state: {reopen: need.id.split(':')[0]}})`. **Answer in chat** →
  `{reopen: u.question_id}`.
- **UncertaintyBox actions:** `verify` with a source URL → Check source; `verify` with a phone →
  `tel:` + digits only; `ask` → Answer in chat. The source line is "name · Updated {Mon D}".
- **Replan:** It's closed, Can't get there, and Something else is wrong (which expands an inline note form; see
  `#components`). Each calls `feedback(site.id, reason, label, note?)`. If the response is a question or an answer, the
  app navigates to `/chat`; otherwise it scrolls `main` to the top. While pending, `main` has `aria-busy` and shows
  "Updating your plan…". On error it shows an ErrorBubble.
- Missing data falls back to: "No meal suggestion yet", "Hours not listed", "No travel info yet", and "Get there" as the
  step title when there is no site.

### 10.3 Map `/map`
| Frame | When |
|---|---|
| `#map-plan` | A plan exists. Fit badges are shown; ordering is fit rank (in_plan 0, none 1, unsure 2, poor_fit 3), then distance. The in-plan card is always expanded (Directions + Details) |
| `#map-noplan` | No plan: no badges, sorted by distance. Shows the selected-card state (`border-2 border-ink`, expanded with Directions only) and the `far` location note |
| `#map-empty` | The query returns `[]`. The reset button sets `when='week'` and `type='all'`. Comments in the frame give the loading, error and locating markup |

Rules:
- `ensureLocation()` runs on mount. The location note shows only for the `fallback` and `far` sources.
- `useQuery(['sites', lat, lng, when, type], getSites)` is enabled once the location source is not `pending`.
- `fit` and `fit_reason` are merged in from `plan.alternatives`, matched by id.
- Defaults are **Today** and **All**.
- The grey grid in the frames stands in for the **Leaflet** map:
  - `MapContainer` with `zoom=14` and `scrollWheelZoom={false}`, and an OSM `TileLayer` with attribution.
  - The user is a `CircleMarker` (radius 8, white 3 px stroke, `#1F6FEB` fill) with a "You are here" tooltip.
  - Sites are `Marker`s with `L.divIcon({html: '<span class="fa-marker[ is-selected][ is-plan]">n</span>'})`, sized
    30 px (38 px when selected), anchored at the centre, with title and alt "n. Name" and `zIndexOffset` 1000 when
    selected.
  - `fitBounds([user, ...sites], {padding: [24, 24], maxZoom: 15})`, or `setView(center, 14)` when there are no sites.
    `panTo` the selected site.
- Clicking a marker selects the site and scrolls its card into view (`block: 'nearest'`). Clicking a card selects it.
- The SiteCard Directions button always uses walking mode.

### 10.4 Action card `/card`
| Frame | When |
|---|---|
| `#card-default` | Toggle **off** (default) and the plan has a sensitive need → generic "What to look for", no detail, no eat checks, sensitive needs dropped, "Health details hidden." |
| `#card-health` | Toggle on: full detail and all needs. Also shows the share-fallback status line |

Rules:
- The content comes from `cardContent(plan, includeHealth, t)` and the share text from `cardText()`. See §13 for the
  privacy rule.
- Share calls `navigator.share({title: 'FoodPath — Action card', text})`. If that is unavailable or throws anything
  other than AbortError, it falls back to `navigator.clipboard.writeText`, which shows "Copied…" on success and
  "Couldn't share. Try Print instead." on failure.
- Print calls `window.print()`, so only the `.print-card` article prints.
- The date uses `toLocaleDateString(en-US | es-US, {year, month: 'short', day})`.
- With no plan, the page shows the empty state (as in `#plan-empty`, but without the icon and body text).

### 10.5 Inspector (debug)
Frame: `#inspector`.
- Rendered only when `inspectOn` is true. The ink bar sits above the page, and its "Open inspector" button opens the
  dialog.
- The dialog is `fixed inset-0` in the app; the frame uses absolute positioning only so it stays inside the gallery.
- It closes on a backdrop click (clicks inside the dialog stop propagation) or Escape. The close button gets focus when
  it opens.
- With no data: "Send a message to see the shared record."
- Render `inspect` defensively. Meta values print as `String(v)`, and latency gets a " ms" suffix.
- "Turn off inspector" closes it and sets `inspectOn` to false.

### 10.6 Gate and offline
- `#gate`: wraps the whole app. Submitting the correct code sets `sessionStorage['fp_access']='1'`. A wrong code sets
  `aria-invalid` and shows the alert, and typing clears the error.
- `#offline`: the `OfflineBanner` sits between the Inspector bar and the page while `useOnline()` is false.

---

## 11. Mock backend

### 11.1 Wiring
`installMockFetch()` wraps `window.fetch`. Any request whose pathname starts with `/api/` is resolved with MSW's
`getResponse(handlers, request)`, and the wrapper honours `request.signal` abort. All other requests use the real fetch.
The MSW service worker is not used because it needs a secure context and would conflict with the PWA service worker.
Tests use `setupServer(...handlers)` from `msw/node` with `onUnhandledRequest: 'error'`. After `listen()`, tests wrap
`fetch` to drop `signal`, because jsdom's AbortSignal is incompatible with Node's fetch.

### 11.2 `POST /api/turn` handler
1. Handle `?fail` (see §4).
2. `conv = readConversation(history, turn)`; `prev = decodeRecord(record)`. A record is
   `btoa(JSON.stringify(RecordState)) + '.mock-signature'`, where `RecordState = {plans, plan_id?, site_id?, needs?: string[]}`.
3. `meta = {request_id: crypto.randomUUID(), assistant_impl:'mock-multi-agent', prompt_version:'mock-p0.2', rules_version:'mock-r0.2', latency_ms}`.
4. If `conv.knowledge` → return an **answer** (the record is unchanged; inspect says "Knowledge answer: the plan record
   is unchanged.").
   Else, if the turn is not feedback and `nextQuestion(conv)` returns a question → return that **question**.
   Else → `buildPlan()` and return a **plan** with the message "I updated your plan." when `prev.plan_id` exists,
   otherwise "Here's your plan.", plus a new record.
5. `inspect` is included only when `req.inspect` is set.
6. With `?stream=1` and an SSE Accept header, the handler streams the 3 status texts spread across the latency, then the
   result.

### 11.3 Conversation engine (`engine.ts`), deterministic
**Questions** (all allow free text and are skippable):

| id | text | short_label | why | options |
|---|---|---|---|---|
| `can_cook` | Can you cook or heat food today? | Can cook today? | If you can cook, a pantry can give you food for several days. If not, a hot meal is better. | yes "Yes", no "No" |
| `health` | Is there a health need I should plan around? | Health needs | Some free meals are high in sugar or salt. This changes which place and food I suggest. | diabetes "Diabetes", high_bp "High blood pressure", allergy "Food allergy", none "None of these" |
| `photo_id` | Do you have a photo ID with you? | Photo ID? | The closest dinner tonight checks ID at the door. Without one, I'll find a place that doesn't. | yes, no |

**Flows:** `lunch` asks `can_cook` then `health`; `dinner` asks `photo_id` only. A message containing
`tonight|dinner|evening|supper` sets the flow to `dinner`; any other food-seeking message keeps the existing flow, or
starts `lunch`.

**Knowledge detection:** the text matches
`/^(what|whats|what's|how|why|is|are|does|do|can)\b.*(mean|is|are|\?)|\bmeaning\b|\bexplain\b/i` **and does not**
match `/\b(need food|hungry|eat|meal|food near|find|pantry|groceries|where)\b/i`. It applies only to `message` turns, and
only when the last history item is not an open question. Knowledge questions are never used to infer needs.

**Answers:**
- If the text mentions `sodium|salt`: '"Low sodium" means 140 mg of sodium or less per serving. Sodium mostly comes from
  salt. Eating less can help keep blood pressure down. On a label, 5% Daily Value or less is low; 20% or more is high.'
  Sources: *U.S. FDA: Sodium in your diet* and *American Heart Association*. Follow-up: "Find low-sodium meals near me".
- If it mentions `sugar|diabet|carb`: a low-sugar explanation. Sources: *CDC: Diabetes meal planning* and
  *U.S. FDA: Added sugars*. Follow-up: "Find low-sugar meals near me".
- Otherwise: a polite "I couldn't find a reliable answer" reply. Source: *MyPlate (USDA)*. Follow-up: "I need food today".

**Fact extraction from free text:**
- "can't cook / cannot cook / no kitchen / no stove / no way to cook|heat" → `canCook=false`;
  "can cook / have a kitchen|stove" → `canCook=true`.
- Health patterns: diabetes `/diabet|blood sugar|low[- ]sugar/`, high_bp `/blood pressure|hypertension/`,
  allergy `/allerg/`, low_sodium `/low[- ]sodium|low[- ]salt/`.
- "no (photo) id / don't have a (photo) id" → `hasId=false`.

Each fact also records **how** it was learned, for the Inspector.

**`readConversation`** replays `[...history, turn]`:
- Assistant turns with a `question_id` mark that question as pending and asked.
- `option` and `correction` turns apply the answer. A correction of `health` resets the health list first. Yes/no
  questions also accept typed yes/no variants.
- `skip` adds the question to `skipped`.
- `feedback` with reason `closed` or `unreachable` adds the site to `excluded`; reason `other` adds the note to
  `otherFeedback`.
- A `message` while a question is pending is treated as a typed answer to it.

It returns `{facts, flow, asked, answeredCount, knowledge}`. **`nextQuestion`** returns the first question in the flow
that is not yet known, not skipped and not already asked, so a question is never asked twice.

### 11.4 Plan builder (`planBuilder.ts`)
- **Candidates:**
  - dinner → `downtown_evening`, then `eastside_supper`.
  - `canCook===true` → `market_pantry`, then `fountain_pantry`.
  - otherwise → `circle_kitchen`, then `massave_lunch`.

  The builder picks the first candidate that is not excluded and not ruled out by missing ID (when `hasId===false` or
  photo_id was skipped and the site `requires_id`). It remembers the first site rejected for ID. As a fallback it picks
  any open hot meal that passes the same checks, then the first candidate.
- **Travel:**
  - Walking if the distance is 1200 m or less: `ceil(d/80)` min, at least 1, with the summary "N-minute walk (0.2 mi)".
  - Otherwise transit: `round(d/350)+4` min, at least 8, with the summary "Bus {route} · about N min, including a short
    walk".
  - Arrival = `max(open+15, now+dur)` if the site is open today and `now+dur < close−15`; leave-by = arrival − dur.
  - Sources: OpenStreetMap when walking, IndyGo for transit; National Weather Service either way.
  - Weather: lunch "Rain likely after 12 PM. Bring an umbrella or a rain jacket."; dinner "Clear and cool tonight,
    around 50°F. Bring a jacket."
- **Window:** "Lunch/Dinner/Breakfast/Open 11:00 AM – 1:00 PM". The label comes from the opening hour (16:00 or later is
  Dinner, before 10:00 is Breakfast) and is "Open" for non-meal sites. It reads "Closed today" when the site is not open
  that day.
- **Unresolved rules:**

| id | When | section/kind | text / consequence |
|---|---|---|---|
| `hours` | `!site.hours_confirmed` | go/verify, source Community Compass (13 days ago), phone | Today's hours aren't confirmed. / If it's closed when you get there, you could miss this meal. Call before you leave. |
| `too_late` | open today but no viable arrival | go/verify | This may be over for today by the time you arrive. / You may need to go tomorrow at the same time, or pick another place. |
| `proof_address` | site = market_pantry | prepare/verify (21 days ago) | They may also ask for proof of address. / Without it you might only get a small emergency bag. Bring a piece of mail if you can. |
| `allergens` | health includes allergy | eat/verify | Allergen information isn't listed for this meal. / It may not be safe for your allergy. Ask staff before you eat, or call ahead. |
| `cook_unknown` | can_cook skipped | eat/ask → can_cook | I don't know if you can cook. / I assumed you can't and picked a hot meal. If you can, a pantry could give you food for several days. |
| `health_unknown` | health skipped | eat/ask → health | I don't know your health needs. / This meal might be high in sugar or salt. |
| `id_unknown` | photo_id skipped | prepare/ask → photo_id | I don't know if you have a photo ID. / I picked a place that doesn't check ID, even though a closer one does. |
| `feedback_i` | each "other" note | other/verify | You said: "{note}" / I can't check this myself. Call the site to confirm before you go. |

- `go.why` (when a closer site was rejected for ID): "{name} is closer but checks photo ID, so I picked a place that doesn't."
- **Needs:**
  - can_cook → "Can't cook today" (stated), "Can cook" (stated) or **"Can't cook" (assumed)** when skipped.
  - Health → one need per condition, labelled Diabetes, High blood pressure, Food allergy or Low sodium, each
    `sensitive:true` with id `health:<x>`. When skipped: "Health needs" (skipped, sensitive).
  - photo_id → "No photo ID" or "Has photo ID", or "No photo ID" (assumed) when skipped.
- **Eat:**
  - Pantry: titles "Groceries for low-sugar meals" (diabetes), "Groceries for low-salt meals" (high blood pressure or
    low sodium), or "Groceries for several days". The reason and avoid list are tailored to the condition.
  - Hot meal: titles "Low-sugar hot meal", "Low-salt hot meal", "Hot dinner" or "Hot lunch". The reason explains the
    cooking situation or the assumption and mentions the site's health options. Diabetes avoid list: "Sweet drinks,
    desserts, white bread". Low-salt avoid list: "Salty soups, chips, processed meats".
- **Changes** (only when `prev.plan_id` exists):
  - "Switched to B: A is closed", "Switched to B: you can't get to A" or "Switched to B to fit what you told me".
  - "Added: X" and "Removed: X" from comparing need labels with `prev.needs`.
  - "Added a check before you go, based on what you told me" when there are other-feedback notes.
  - When none of these apply: "Nothing else changed. This is still the best option I found".
- **Alternatives:** every site goes through `toSite()` and `fitFor()`. The first matching rule wins:
  1. The chosen site → `in_plan`.
  2. Excluded → `poor_fit`, "You said it's closed" or "You said you can't get there".
  3. Can't cook (or skipped) and the site offers groceries → `poor_fit`, "Groceries · needs a kitchen".
  4. No ID and `requires_id` → `poor_fit`, "Photo ID required".
  5. Closed today → `poor_fit`, "Closed today".
  6. Past closing → `poor_fit`, "Closed for the rest of today".
  7. Hours not confirmed → `unsure`, "Hours not confirmed".
  8. The user has health needs and the hot meal has no health options → `unsure`, "Menu not listed".
- `toSite()` computes `distance_m` and `open_now`. `hours_today` is "11:00 AM – 1:00 PM", or
  "Closed today · Mon, Tue … range" when the site is not open that day.
- Plan id is `plan-<n>`. `questions_asked = answeredCount` (answered plus skipped).
- **Inspect:** needs with how they were learned; evidence (hours, ID policy, distance and travel, weather, each with a
  source); unresolved issues; `plan_id`; `last_changes`.
- `parseClientTime` reads the wall-clock day and minutes from the ISO string and ignores the offset.

### 11.5 `GET /api/sites` handler
- Filter `when`: `week` keeps every site; otherwise keep sites open today. `now` additionally requires `open_now`.
- Filter `type`: `meals` keeps `hot_meal` only; `groceries` keeps everything except `hot_meal`.
- Map each site with `toSite(origin, ?now)` and sort by distance.

### 11.6 Site data (fictional; phones are `(317) 555-01xx`)
`MockSite` adds `schedule {days (0 = Sunday), open, close as "HH:MM"}`, `hours_confirmed`, `requires_id`, `bus_route`,
`documents[]`, `appointment?`, `eligibility?` and `health_options?` to `Site`.

| id | name | type | cost | lat, lng | days | hours | conf | ID | bus | documents / notes | summary |
|---|---|---|---|---|---|---|---|---|---|---|---|
| circle_kitchen | Circle City Community Kitchen (120 N Meridian St, (317) 555-0142) | hot_meal | free | 39.7712, -86.1572 | daily | 11:00–13:00 | **no** | no | 8 | none; health_options | Hot lunch · low-sugar and low-salt options listed |
| massave_lunch | Mass Ave Neighborhood Lunch (640 Massachusetts Ave, (317) 555-0177) | hot_meal | free | 39.7753, -86.1492 | daily | 11:30–13:30 | yes | no | 17 | none; health_options | Hot lunch · vegetable plate every day |
| downtown_evening | Downtown Evening Meal | hot_meal | free | 39.7672, -86.1597 | daily | 17:00–19:00 | yes | **yes** | 8 | Photo ID | Hot dinner · photo ID checked at the door |
| eastside_supper | Eastside Supper Table | hot_meal | free | 39.7745, -86.1436 | daily | 17:00–19:30 | yes | no | 10 | none; health_options | Hot dinner · no ID needed |
| market_pantry | Market Street Food Pantry | pantry | free | 39.7682, -86.1502 | daily | 09:00–19:00 | yes | yes | 3 | Photo ID, A bag or box for groceries; eligibility "Once a week per household" | Groceries · fresh produce, eggs, beans |
| fountain_pantry | Fountain Square Pantry | pantry | free | 39.7553, -86.1418 | Mon–Sat | 10:00–14:00 | yes | no | 22 | A bag or box for groceries; appointment "Call ahead for a diabetes-friendly box" | Groceries · diabetes-friendly box on request |
| city_market_bucks | City Market Fresh Bucks | grocery_program | low_cost | 39.7686, -86.1543 | Tue, Thu, Sat | 09:00–14:00 | yes | no | 3 | SNAP (EBT) card | SNAP dollars count double on fruit and vegetables |
| canal_cafe | Canal Walk Community Café | hot_meal | low_cost | 39.7834, -86.1643 | Mon–Fri | 07:00–09:30 | yes | no | 28 | none | Breakfast · pay what you can |
| mobile_market | Southside Mobile Produce Market | mobile | free | 39.7591, -86.1593 | Thu | 15:00–17:00 | yes | no | 8 | A bag | Free produce truck · Thursdays |

Give every site a fictional downtown address and a `(317) 555-01xx` phone. Export `siteById(id)`.

### 11.7 Demo scenarios (`?scenario=`)
| ID | Title | Steps | Expected result |
|---|---|---|---|
| A | Clarification + Why | "I need food today" → Can you cook? **No** → Health? **Diabetes** | Low-sugar hot meal at Circle City Community Kitchen; 1 check ("hours not confirmed", with Call and Check source); "2 questions asked" |
| B | Replanning | After A, **It's closed** | Mass Ave Neighborhood Lunch; What changed: "Switched to Mass Ave Neighborhood Lunch: Circle City Community Kitchen is closed" |
| C | Knowledge Q&A | "What does low sodium mean?" | Answer, 2 source chips, follow-up chip, no plan |
| D | Situational question | "Where can I eat tonight?" → Photo ID? **No** | Eastside Supper Table; `go.why` explains that Downtown Evening Meal checks ID |
| E | Skip | "I need food today" → **Skip** can cook → Health? **None of these** | "Assumed: Can't cook" dashed chip; an `ask` issue with "Answer in chat" that reopens the question |

Free text also works. For example, "I need food today, I can't cook and I have diabetes" goes straight to the plan.

---

## 12. i18n

Every UI string goes through `t()`. Namespaces and keys in `en.json` (`es.json` mirrors them):

- `app`: name, disclaimer, aiNote, offline, switchLanguage.
- `nav`: label, chat, plan, map.
- `chat`: heading, intro, `quick.{food_today,eat_tonight,low_sodium}`, scenario, messages, inputLabel,
  inputPlaceholder, privacyHint, send, voice, voiceSoon, why, orType, skip, skipped, corrected, change, pickNew,
  cancel, sources, planReady, planRevised, seePlan, `questionsAsked_one/_other`, startOver, tryAgain, and `loading[]`
  (an array).
- `errors`: generic, timeout, network.
- `plan`: title, subtitle, back, needs, needsNone, assumed, skippedNeed, changeNeed, `checkBanner_one/_other`, eat, go,
  prepare, getThere, limit, noEat, noSite, noHours, `cost.{free,low_cost,fee}`, documents, appointment, eligibility,
  noneListed, leaveBy, arriveBy, noTravel, sources, unconfirmed, checkSource, call, answerInChat, updated, whatChanged,
  replanTitle, `replan.{closed,unreachable,other}`, otherLabel, otherSend, updating, directions, share, otherPlaces,
  emptyTitle, emptyBody, goChat, opensNewTab, steps, stepOf, stepN, now, done, markDone, basedOn, at,
  `step.{prepare,prepareNothing,go,goNoSite,eat}`.
- `map`: title, subtitleRanked, subtitleDistance, fallback, fallbackFar, locating, filterLabel,
  `filter.{now,today,week}`, typeLabel, `type.{meals,groceries,all}`, `fit.{in_plan,unsure,poor_fit}`, empty, tryWeek,
  loading, openNow, details, you, mapLabel, list.
- `card`: title, subtitle, includeHealth, includeHealthHint, seek, where, prepare, getThere, check, needs, generated,
  print, share, copied, shareFailed, noneListed, `generic.{hot_meal,pantry,mobile,grocery_program,other}`,
  healthHidden.
- `inspector`: title, subtitle, open, close, off, needs, evidence, unresolved, plan, planId, lastChanges, meta,
  questionsAsked, none, raw, empty.
- `gate`: title, body, label, submit, wrong.

The full English copy appears in context in `design/index.html` (every frame uses the real `en.json` strings). Init options: `fallbackLng 'en'`, `escapeValue: false`,
`initImmediate: false`. Mock content is English only; the real backend answers in the request `locale`.

`errorMessage(err, t)` returns `ApiError.message` if there is one. Otherwise TIMEOUT maps to "Taking too long. Please
try again.", NETWORK to "Can't reach the server. Check your connection and try again.", and anything else to "Something
went wrong. Please try again."

---

## 13. Non-functional requirements

**Privacy**
- No accounts, no cookies, no analytics.
- Session data lives in sessionStorage only (keys `fp_session`, `fp_lang`, `fp_access`).
- Location is rounded to 3 decimals before it leaves the device.
- The AI disclosure is shown on the first screen, and the input hint warns against sharing names and phone numbers.
- Health details are left off the action card and the shared text by default. Unknown sensitivity is treated as
  sensitive.
- Never infer housing, health or substance-use needs. Only use what the user states.

**Accessibility (WCAG 2.1 AA)**
- 44 px touch targets, 17 px body text, Atkinson Hyperlegible, 4.5:1 contrast.
- Icon-only buttons have labels, and external links have a sr-only "(opens in a new tab)".
- `aria-live` on the chat log and on What changed. `role="status"` or `role="alert"` on async states.
- `aria-pressed` on toggles. Selection never relies on colour alone.
- Full keyboard use and a visible focus ring. The Inspector dialog manages focus and closes on Escape.
- Axe must report no WCAG 2a, 2aa or 21aa violations on any screen (the Leaflet container is excluded).

**Performance and offline**
- Initial JS under 200 KB gzip. The map route and Leaflet are lazy-loaded, and the mock code loads through a dynamic
  import in `main.tsx`.
- PWA settings: `registerType: 'autoUpdate'`, `injectRegister: false` (registered in `main.tsx` only when
  `import.meta.env.PROD`). Manifest: name and short_name FoodPath, theme `#1E6A4C`, background `#F5F6F2`, standalone,
  start_url `/chat`, 192 and 512 icons plus a maskable 512. Workbox: globPatterns `**/*.{js,css,html,svg,png,woff2}`,
  navigateFallback `/index.html`, denylist `/^\/api\//`.
- Show the offline banner when the browser goes offline. The last plan stays visible.

**Security and exposure**
- The dev and preview servers bind to `127.0.0.1` only (strictPort). Reach them from a laptop over an SSH tunnel.
- Deploy behind nginx with HTTPS (geolocation requires it), basic auth, and `X-Robots-Tag: noindex, nofollow`.
- `/assets/` gets a 1-year immutable cache. `sw.js` and `index.html` are `no-cache`. SPA fallback is
  `try_files $uri $uri/ /index.html`. In live mode, proxy `/api/` to the backend on the same origin.

---

## 14. Tests

**Vitest** (jsdom, `src/**/*.test.{ts,tsx}`, setup imports jest-dom and runs `cleanup()` plus `sessionStorage.clear()`
after each test). `renderApp(path)` calls `history.replaceState` (so the handlers can read the URL params), then renders
`MemoryRouter` + `Providers` (a QueryClient with no retries) + `AppRoutes`. Mock latency is 0 when `MODE === 'test'`.

Required coverage, using the clock `?now=2026-10-15T10:30`:
- **Scenario A:** the AI note is shown; the plan is reached without typing; "2 questions asked". The Go step region
  "Step 2 of 3: Go" contains the hours issue, its consequence, a `tel:3175550142` link, Check source and "Free". The
  Prepare step shows "Nothing to bring". Leave-by and arrive-by text is present. The Directions href contains
  `travelmode=walking`.
- **Plan steps:** the region labels are exactly Step 1 of 3: Prepare / Step 2 of 3: Go / Step 3 of 3: Eat. "Mark done"
  toggles to "Done" with `aria-pressed=true`. The banner has a "Step 2" button.
- **Scenario B:** the What changed region contains the switch text, and the heading becomes "Go to Mass Ave
  Neighborhood Lunch".
- Scenarios C, D and E, skip and correct, the error and retry path (`?fail=once`), and the Inspector.
- `engine.test.ts`: knowledge detection, flows, and that no question is asked twice.
- `adapters.test.ts`: defensive defaults, and that unknown sensitivity is treated as sensitive.
- `card.test.ts`: with health off, the text contains none of `Diabetes|sugar|Desserts|Allergen`, contains
  "A free hot meal", "Can't cook today", the hours check and the disclaimer. With health on, it includes the title and
  the condition.

**Playwright** (`e2e/main-flow.spec.ts`, Pixel 7 Chromium, geolocation denied, start at
`/chat?fast=1&now=2026-10-15T10:30`). One flow: quick start → No → Diabetes → See your plan → It's closed (What changed
mentions Mass Ave) → Save or share (the card does not contain "Diabetes") → Map tab (fallback note shown, `.fa-marker`
visible, "In your plan" shown). Run an axe check on each screen.

---

## 15. Backend swap

1. Set `VITE_API_MODE=live` and `VITE_API_BASE_URL`.
2. Run `npm run gen:api` to write `src/api/generated/schema.d.ts` from `/api/openapi.json`.
3. Map the generated types in `adapters.ts` only. Pages and state stay the same.

The backend design is in `docs/backend-design.md`.

---

## 16. Build order for an agent

Read `design/index.html` **before** step 5, and keep it open while building UI.

1. Scaffold Vite React TS and add the dependencies, fonts, `index.html`, public assets and the PWA config. Copy
   `tailwind.config.js` and `src/styles/index.css` from the config and style blocks in `design/index.html`.
2. Write `api/types.ts`, `adapters.ts`, `client.ts` (with adapter tests).
3. Write the mock layer: `sites.ts`, `time.ts`, `engine.ts`, `planBuilder.ts`, `handlers.ts`, `browser.ts` (with
   engine tests).
4. Write `state/location.tsx`, `state/session.tsx`, `i18n.ts` and the locales. Take the English strings from the frames.
5. Build `icons.tsx` from the HTML's `<symbol>` sprite, then the shell (App, Header, BottomNav and Banners, from
   `tpl-shell`) and AccessGate (`#gate`).
6. Build the components from `#components`, then the pages, frame by frame:
   - Chat (`#chat-*`)
   - Plan (`#plan-*`)
   - Card (`#card-*`, plus `lib/card.ts` with card tests)
   - Map (`#map-*`, with MapView and SiteCard; lazy-loaded)
7. Build the Inspector (`#inspector`), the offline banner (`#offline`) and the scenario hints.
8. Write the flow tests and the Playwright and axe test, then the nginx sample and README.
9. **Visual check:** run the app with `?fast=1&now=2026-10-15T10:30`, play scenarios A–E, and compare each screen with
   its frame.

**Done when:** `npm run typecheck`, `npm test` and `npm run e2e` all pass. Scenarios A–E behave as in §11.7. A plan can
be reached without typing. The initial JS bundle is under 200 KB gzip.

**Not built:**
- Provider view (`/provider`): pending a decision.
- Trade-off box and `compare` unresolved kind: removed from the v0.2 spec.
- Real voice input: the mic button only shows a placeholder.
