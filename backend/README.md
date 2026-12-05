# FoodPath backend

FoodPath is a chat assistant that helps a person find food assistance (and related services) near them. The person
describes what they need in plain language; the backend asks a few targeted clarifying questions only when the answer
would change which place it recommends, then searches a directory of service sites and returns a **plan**: one
recommended site per need.

This backend implements `../backend-design.md` (v1, launch tier). Its reasoning engine is a port of the research
repo's fan-out workflow (`../Receiver-Conditioned-Clarification-.../rclup`) with the paper's App. G defaults.

- [Quick start](#quick-start)
- [Architecture at a glance](#architecture-at-a-glance)
- [The main flow: one `/api/turn` request](#the-main-flow-one-apiturn-request)
- [Inside the engine: one cycle](#inside-the-engine-one-cycle)
- [Conversation state](#conversation-state)
- [Adapters and configuration](#adapters-and-configuration)
- [Site data pipeline](#site-data-pipeline)
- [API reference](#api-reference)
- [Privacy, limits and cost controls](#privacy-limits-and-cost-controls)
- [Testing](#testing)
- [Status](#status)

---

## Quick start

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q                       # core, contract (memory + DynamoDB via moto), API, local admin
.venv/bin/python -m foodpath.app.local    # http://127.0.0.1:8080, interactive docs at /docs
```

`foodpath.app.local` loads `local.env`: a deterministic **fake model**, in-memory stores, ten fictional demo sites
(`data/demo_sites.*`) and `AUTH=local`. It seeds the admin's profile and one saved plan, then starts uvicorn. No AWS
account or network access is needed.

Try a conversation (credentials are in `local.env`, for local runs only):

```bash
TOKEN=$(curl -s -X POST localhost:8080/api/auth/login -H 'content-type: application/json' \
  -d '{"username":"admin","password":"foodpath-local-admin"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

# first message: no session_id, the server creates one and returns it in the first SSE event
curl -N -X POST localhost:8080/api/turn -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"text":"I need food in Maple County"}'

# answer the question: send the same session_id back
curl -N -X POST localhost:8080/api/turn -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"session_id":"<from the session event>","text":"Saturday morning works"}'
```

A Postman collection is in `postman/`. Signing in is optional for `/api/turn`; guests can chat too.

---

## Architecture at a glance

The code follows a **ports and adapters** (hexagonal) layout. The engine in `core/` is pure Python: it never imports
boto3, FastAPI or anything that does I/O directly (a test enforces this). Everything external is reached through a
`Protocol` in `ports/`, and `app/container.py` picks the concrete adapters from environment variables.

```mermaid
flowchart LR
    client["Web client"] -->|"HTTPS + SSE"| api

    subgraph app["app/"]
        api["api.py<br/>FastAPI routes, SSE"]
        limits["limits.py<br/>rate limits, spend breaker"]
        container["container.py<br/>picks adapters from env"]
    end

    subgraph core["core/ (pure domain logic)"]
        turn["turn.py<br/>handle_turn()"]
        engine["engine/<br/>intake, receivers, joint,<br/>controller, planner, repair,<br/>retriever, wording"]
        models["models.py / config.py"]
    end

    ports["ports/<br/>LLMPort, SiteRepository,<br/>SessionStore, UserRepository,<br/>PlanRepository, QuotaCounter,<br/>FieldEncryptor, Metrics"]

    subgraph adapters["adapters/"]
        llm["llm_bedrock | llm_fake"]
        sites["sites_memory<br/>(file or s3://)"]
        stores["dynamodb | memory_stores"]
        misc["crypto (KMS | local)<br/>auth_cognito (Cognito | local)<br/>metrics (CloudWatch EMF | stdout)"]
    end

    api --> limits
    api --> turn
    container -.builds.-> adapters
    turn --> engine
    engine --> ports
    ports -.implemented by.-> adapters
```

```
foodpath/
  core/            pure domain logic: no boto3, no HTTP
    models.py      SessionState, Site, SearchProgram, Plan, events
    config.py      EngineConfig (paper defaults; every cost lever is an ENGINE_* variable)
    turn.py        handle_turn(state, message, deps, cfg): the engine's single entry point
    engine/        the reasoning steps (see "Inside the engine")
  ports/           Protocol interfaces the core depends on
  adapters/        v1 (AWS) implementations + dev/test implementations of the ports
  app/             api.py (FastAPI + SSE), container.py (adapter wiring), limits.py, local.py (local runner)
  ingestion/       convert.py (raw CSV -> versioned sites file), s3_handler.py (converter Lambda)
data/              ten fictional demo sites for development
postman/           Postman collection for the local server
tests/             core, contract (adapters), api
```

**Deployment shape.** One Docker image (`Dockerfile`) runs either on AWS Lambda (through the Lambda Web Adapter, with
response streaming) or on ECS as a plain uvicorn server. Because every request may land on a different instance,
the server keeps nothing in memory between requests: conversation state lives in the `SessionStore` (DynamoDB), and
users, profiles, plans and history in the `UserRepository` / `PlanRepository` / `HistoryRepository` (Aurora PostgreSQL
Serverless v2 when deployed).

---

## The main flow: one `/api/turn` request

The research workflow was a loop that *pulled* answers from a simulated person. A web API instead receives **one
person message per request**, so the loop is inverted: each request loads the conversation, appends the new message,
runs the engine until it either **asks a question** or **produces a plan**, saves the state, and ends.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant A as api.py /api/turn
    participant L as limits.admit_turn
    participant S as SessionStore
    participant E as core.turn.handle_turn
    participant M as LLM / SiteRepository

    C->>A: POST {session_id?, text} (+ optional Bearer token)
    A->>A: verify token (guest if none), check length (413)
    A->>S: load(session_id)
    A->>A: owner check (403 if the session belongs to another user)
    A->>L: per-session rate, spend pause, daily cap, turn lock
    L-->>A: ok + EngineConfig (economy mode if spend is high)
    A-->>C: SSE event: session {session_id, trace_id}
    A->>E: handle_turn(state, text, deps, cfg)
    loop engine work
        E->>M: model calls, site searches
        E-->>A: StatusEvent
        A-->>C: SSE event: status
    end
    E-->>A: StateEvent(new state)
    A->>S: save(state, expected_version) (optimistic concurrency)
    E-->>A: QuestionEvent | PlanEvent | ErrorEvent
    A-->>C: SSE event: question | plan | error
    A->>S: release turn lock
    A->>L: record token spend
```

Things worth knowing about this flow:

- **Exactly one final event.** Every turn ends with one `question`, one `plan`, or one `error`. On `error` the state
  is not saved, so the client can simply retry the same message.
- **Status events and heartbeats.** While the engine works the client sees `status` events ("Reading your
  message…", "Checking places and hours…"), and a `: keep-alive` comment every 5 s so proxies do not time out.
- **One turn at a time per conversation.** `acquire_turn` is a short lock; a second concurrent message gets 429.
  `save` uses a version number, so a conversation edited from two windows yields a `conflict` error instead of
  silently losing a message.
- **Client disconnects do not lose work.** If the client goes away mid-turn, the turn still finishes and is saved.
- **After a plan,** the next message in the same session starts a fresh search, keeping the conversation history.

---

## Inside the engine: one cycle

`core/turn.py` runs this cycle. Model calls are used to *read* the conversation; every decision (what to ask, when to
search, which candidates are valid) is made by deterministic code.

```mermaid
flowchart TD
    msg["Person message appended to SessionState"] --> pend{"Was the last question<br/>a repair question?"}
    pend -- yes --> rr["repair.interpret_reply<br/>reply -> field overrides"]
    rr -- "needs a concrete value" --> askf["Ask follow-up question"]
    rr -- "overrides applied" --> ctrl
    pend -- no --> intake

    subgraph sender["Sender (understand the request)"]
        intake["intake: 1 greedy + S sampled LLM drafts<br/>-> needs + 5 fields each"]
        ground["grounding: drop values not traceable<br/>to the person's own words"]
        recv["receivers (parallel, cached):<br/>access / schedule / logistics"]
        joint["joint: combine into weighted<br/>interpretations (Omega)"]
        intake --> ground --> recv --> joint
    end

    joint --> ctrl{"controller: value of information<br/>(2-step lookahead)"}
    ctrl -- "a question is worth asking" --> word["wording: LLM draft,<br/>validated or template"] --> askq["QuestionEvent"]
    ctrl -- commit --> plan["planner: greedy interpretation<br/>-> one SearchProgram per need"]
    plan --> search["SiteRepository.search"]
    search -- "some need has no match" --> diag["repair.diagnose_relaxation:<br/>which constraint, if relaxed, helps?"]
    diag --> askfb["Fallback question:<br/>'could your schedule change?'"]
    search -- "matches found" --> retr["retriever: LLM picks one site per need,<br/>validated against results"]
    retr --> planev["PlanEvent"]
```

### The steps, module by module (`core/engine/`)

| Step | Module | What it does | Uses the model? |
|---|---|---|---|
| **Intake** | `intake.py` | Reads the whole conversation and extracts each *need* (e.g. "groceries", "a meal for my kid") with a service category and five search fields: `location`, `schedule`, `intake_methods`, `available_documents`, `eligibility`. Each field is `unknown`, `none` (no constraint), or a concrete value. | Yes: 1 greedy + `S` sampled drafts |
| **Packets** | `packets.py` | Groups the drafts into a *candidate packet*: distinct interpretations with weights (how many drafts agreed). Disagreement between drafts is how the engine detects ambiguity. | No |
| **Grounding** | `grounding.py` | Rejects values the person never said (e.g. a model inventing `low_income`). Documents/eligibility must appear in the person's replies. | No |
| **Receivers** | `receivers.py` | Three domain specialists, `access` (intake, documents, eligibility), `schedule`, `logistics` (location), each see only their projection of the intake candidates (never the dialogue) and report the obligations each candidate implies. Results are cached in the session by projected input, so an unchanged field is not re-asked of the model. | Yes, in parallel |
| **Joint** | `joint.py` | Combines intake × receiver candidates into at most `omega_max` weighted joint interpretations. | No |
| **Planner** | `planner.py` | Turns an interpretation into `SearchProgram`s; builds the *menu* of possible clarifying questions (disagreements, unknown fields, contradictions) and the information the controller needs. | No |
| **Controller** | `controller.py` | Ask-or-commit decision. Scores each menu question by its *decision-relevant value of information*: how much probability mass sits on interpretations that would lead to a different search result, minus a per-question cost, with 2-step lookahead. Asks the best question only if its value is positive. | No |
| **Wording** | `wording.py` | Phrases the chosen question for the person. A model draft is kept only if it is one question, lists no options, and mentions every target field; otherwise a template is used. | Yes, greedy only |
| **Search** | `adapters/sites_memory.py` | Hard AND filters across fields, OR within a field; identical semantics to the HoosierHelp benchmark. | No |
| **Repair** | `repair.py` | When a need has no matches, tries relaxing constraints in a fixed order to find the smallest change that recovers results, then asks the person whether that constraint can change. Their reply becomes field overrides applied to every interpretation. | Yes, greedy (reply interpretation) |
| **Retriever** | `retriever.py` | Picks one site per need from that need's own results. Picks are validated in code; the model's free-text message is never shown. With a starting point it is skipped: the quickest place the person fits wins. | Yes (no starting point only) |

### Starting point and travel levels (no model calls)

The app first asks where the person starts: the phone's location, or a typed address checked by `POST /api/location`
(`core/geo.py` offline gazetteer, `adapters/geocode.py` Census/OpenStreetMap). With a starting point, the search area
is its county and every county within 30 miles, set in code after the model steps; the 12 nearest matches (straight
line) are then timed by `adapters/otp.py` (OpenTripPlanner: a walking route and the fastest transit trip at the day and
time the person asked for, else now; distance estimates when `OTP_URL` is unset or the server fails). Each place gets
a level (`core/travel.py`):

| Level | Reachable within |
|---|---|
| 1 | a 20-minute walk |
| 2 | 30 minutes, walking or by transit |
| 3 | an hour, walking or by transit |
| 4 | the person's county, any time |

The search starts at level 1. When a need has matches but none within the agreed level, the person is asked (Yes/No)
before going to the next level that has one, naming the closest place and how long it takes; nothing beyond level 4.
"No" ends the search at the current level. The repair step never relaxes location when a starting point is set.
Times are cached in the session (`travel_cache`), so a "yes" does not look them up again.

Shared helpers: `parsing.py` (lenient tool-call/JSON parsing; one parser for all roles), `vocab.py` (categories,
field normalization, the health-related eligibility values).

### Budgets and guardrails

All in `core/config.py` (`EngineConfig`), overridable with `ENGINE_<FIELD>` environment variables:

- `max_agent_turns` (8): questions + searches + final answer per conversation. When ≤ 2 turns remain, the engine
  stops asking and commits.
- `items_budget` (2): clarifying questions the controller may spend.
- `max_repair_rounds` (2): fallback questions after empty searches.
- `max_calls_step` (60) / `max_calls_episode` (180): model calls per turn / per conversation. Past the limit, calls
  degrade to greedy-only (no sampling).
- If every draft of a role is invalid, the call is retried once; if it fails again the turn ends with
  `invalid_model_output`.

---

## Conversation state

Everything the engine needs to remember between requests lives in `SessionState` (`core/models.py`), serialized as
JSON in the session store (TTL 24 h in DynamoDB). Key fields:

| Field | Purpose |
|---|---|
| `messages` | The dialogue (`person`, `agent`, and `system` notes such as search outcomes) |
| `pending` | What the last question was waiting for (`clarify`, `category`, `fallback`, `fallback_followup`) |
| `joint` | Last joint packet, reused when the person answers a repair question |
| `receiver_cache` | Receiver outputs keyed by their projected input |
| `asked`, `asked_qids`, `items_used` | Which (need, field) pairs were already asked, so nothing is asked twice |
| `found`, `executed_programs`, `repair_rounds` | Search progress; prevents re-running a search that already came back empty |
| `latest_plan`, `done` | The last plan; saving a plan (`POST /api/plans`) copies it from here |
| `version` | Optimistic-concurrency counter |

---

## Adapters and configuration

`app/container.py` is the only module that knows which environment it runs in. **Every selector is required**: a
deployment never falls back to fake or in-memory adapters by accident.

| Variable | v1 (deployed, AWS) | Local dev | v2 (planned) |
|---|---|---|---|
| `LLM_BACKEND` | `openrouter` (`MODEL_ID=qwen/qwen3-32b`, key via `OPENROUTER_API_KEY_SECRET_ARN`) or `bedrock` (`MODEL_ID`, `AWS_REGION`) | `fake`, or `openrouter` with `OPENROUTER_API_KEY_FILE` | same |
| `SITE_REPO` | `memory` with `SITES_URI=s3://bucket/sites` | `memory` with a file path | `postgis` |
| `SESSION_STORE` | `dynamodb` (`TABLE_NAME`) | `memory` | `redis` / `postgres` |
| `USER_STORE` | `postgres`: Aurora via the Data API (`PG_CLUSTER_ARN`, `PG_SECRET_ARN`, `PG_DATABASE`), or a direct connection with `DATABASE_URL`; or `dynamodb` | `memory` | `postgres` |
| `QUOTA_STORE` | `dynamodb` | `memory` | `redis` |
| `CRYPTO` | `kms` (`KMS_KEY_ID`) | `local` | `kms` |
| `AUTH` | `cognito` (`COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID`) | `local` (`ADMIN_*`, `LOCAL_USERS`) | `cognito` |
| `METRICS` | `cloudwatch` (EMF log lines) | `stdout` | `cloudwatch` |

The remaining v2 selectors (`SITE_REPO=postgis`, `SESSION_STORE=redis|postgres`, `QUOTA_STORE=redis`) are recognized
but rejected with a clear "not implemented yet" error.

**Notable adapter behaviour**

- `llm_bedrock.py`: Bedrock Converse API; boto3 calls run on a thread pool bounded by `LLM_MAX_INFLIGHT`; throttling is
  retried inside botocore. Structured tool use is rendered back to `<tool_call>` text so the core keeps one parser.
- `llm_openrouter.py`: OpenRouter chat completions. Thinking off (`reasoning.effort=none`), routing restricted to
  providers that honour every parameter and do not collect data, 1 greedy + n sampled draws as parallel requests,
  retries on 429/5xx, structured tool calls rendered to `<tool_call>` text. Key from `OPENROUTER_API_KEY`,
  `OPENROUTER_API_KEY_FILE` or `OPENROUTER_API_KEY_SECRET_ARN`; options `OPENROUTER_ZDR`, `OPENROUTER_SEED`,
  `OPENROUTER_REASONING=omit`. Local run with the real model:
  `LLM_BACKEND=openrouter OPENROUTER_API_KEY_FILE=~/.config/foodpath/openrouter.key .venv/bin/python -m foodpath.app.local`
- `llm_fake.py`: keyword-rule model that emits well-formed tool calls, so the whole engine runs end to end offline. It
  is for plumbing, not for measuring quality.
- `dynamodb.py`: single table, on-demand, TTL on `expires_at`. Sessions and counters always; the `USER#` items only
  with `USER_STORE=dynamodb`:

  | PK | SK | Item |
  |---|---|---|
  | `SESSION#<sid>` | `STATE` | state JSON (gzip in `state_z` above 100 KB), version, turn lock, expiry (+24 h) |
  | `USER#<sub>` | `PROFILE` | language, consents, prefs, encrypted health and location, created_at, version; `GSI1PK=USERS`, `GSI1SK=<created_at>#<sub>` |
  | `USER#<sub>` | `PLAN#<ulid>` | plan JSON, encrypted health fields, site data version |
  | `USER#<sub>` | `HISTORY#<ulid>` | needs, site ids, outcome, filters, encrypted health fields, expiry (+90 days) |
  | `QUOTA#<key>#<bucket>` | `COUNT` | counter, expiry |

  `GSI1` (keys + `created_at`, `language`) serves the admin user list.
- `postgres.py` + `pg_executor.py`: tables `users`, `profiles`, `plans`, `history` (`adapters/pg_migrations/`), all
  cascading from `users`. The same SQL runs through the RDS Data API (deployed: no VPC for the Lambda; a paused cluster
  is retried while it wakes) or psycopg with `DATABASE_URL`. Encrypted values are stored as base64 text; expired history
  is filtered on read and purged in small batches on write (Postgres has no TTL). Migrations:
  `python -m foodpath.adapters.pg_migrate` (run automatically after each deploy).
- `sites_memory.py`: the whole sites file is loaded into memory. With an `s3://` URI it reads the `current` pointer and
  re-checks it every few minutes, so a new data version rolls out without a deploy.

**Other settings** (`Settings` in `container.py`): `DAILY_CAP` (500 turns/day), `SESSION_PER_MINUTE` (10),
`MAX_MESSAGE_CHARS` (2000), `SPEND_ECONOMY_USD_DAY`, `SPEND_PAUSE_USD_DAY`, `PRICE_IN_PER_M` / `PRICE_OUT_PER_M`,
`CORS_ORIGINS`, `ENABLE_DOCS`, `HISTORY_DAYS` (90), `ORIGIN_VERIFY_SECRET` (set behind CloudFront).

---

## Pantry guide: what to take from the place

Every plan item whose place is a food pantry or meal site carries `guide`, built by `core/engine/guide.py` with no
model calls:

```jsonc
"guide": {
  "kind": "pantry",                                   // or "meal" (hot meal: title, reason, avoid, tips only)
  "title": "Groceries for low-salt meals",            // matches the frontend's Plan.eat.title
  "reason": "Picked for your high blood pressure. What the pantry has changes from day to day. Take these if you see them.",
  "avoid": "Canned tuna, salmon or chicken, Breakfast cereal, ...",       // Plan.eat.avoid
  "take":    [{"category": "rice_grains", "label": "Rice and grains", "why": "...", "examples": ["White rice", "Brown rice"],
               "notes": ["Cook it without adding salt."], "fit": 0.9}],
  "pick":    [{"category": "canned_beans", "label": "Canned beans", "why": "...; pick versions that are low sodium or no salt added",
               "examples": ["Black beans (low sodium)", "Kidney beans (low sodium)"]}],
  "go_easy": [{"category": "snacks_sweets", "label": "Chips, cookies and candy", "why": "often high in salt"}],
  "skip":    [{"category": "milk", "label": "Milk", "why": "needs a fridge"}],     // ruled out by living limits / allergy
  "tips": ["Rinse canned beans and vegetables under water ..."],
  "assumptions": ["You told me you don't have a stable place to stay, so I assumed ..."],
  "basis": {"rules_version": "...", "conditions": ["High blood pressure"], "living": [], "assumed": [], "not_used": [], "sources": [...]},
  "note": "General food guidance from public nutrition data, not medical advice. ..."
}
```

- **Inputs**: health conditions and diets (`health.conditions`, `health.dietary`) and living limits (`health.living`:
  `no_kitchen`, `no_refrigeration`, `no_can_opener`, `limited_storage`, `dental_problems`) from `PUT /api/me`, used only
  with the health consent; plus the conversation: "homeless" eligibility makes the guide **assume** no kitchen, fridge
  or can opener and little storage, and it says so in `assumptions`. Guests get a generic guide.
- **Reference data** (`foodpath/data/nutrition/`, packaged in the image; see `SOURCES.md` for provenance, the authors'
  permission and every change to their rules): a USDA FNDDS food table via GLEN-Bench, NGQA's per-100 g nutrient
  thresholds and GLEN's condition map, a pantry-category map onto WWEIA food categories, living-limit flags. Rules,
  pantry map and living flags are **drafts** to be reviewed by a dietitian and partner pantries/shelters.
- **Privacy**: a guide shaped by health or living limits reveals them, so saved plans and history keep only
  `{"kind", "private": true}` in the clear and the guide itself in the encrypted health part
  (`GET /api/plans?include_health=true` → `health.guides[need_id]`).
- `FOOD_GUIDE=0` turns the guide off. Rebuild the food table: `python -m foodpath.ingestion.food_convert`.

## Nutrition questions (`core/nutrition_qa/`)

"Can I eat canned chili with my diabetes?" is answered beside the search, following the Nutrition Q&A Module Spec
(2026-11-09). **Off unless `NUTRITION_RECS_ENABLED=1`** (on in `local.env`; CDK context `nutritionQa`, default off) until
the rule data has clinical sign-off. Off, nutrition questions get a fixed "not yet" reply instead of entering the search.

- **Routing** (`text.py`, no model call): a nutrition question is recognised from its wording ("can I eat", "is X ok",
  "which is better", "what's in X", a medicine next to a food). Requests for help ("where", "pantry", "near me") always go
  to the search. A search question that was waiting stays waiting; the answer offers it again in `follow_ups`. The
  intake never reads nutrition messages (they are tagged `kind: "nutrition"` in the session).
- **Pipeline** (`service.answer_nutrition_question`): question type → link the food to FNDDS (`link.py`; one clear
  match continues, several go back as a `question` with numbered options, none says so) → the conditions the person
  stated **in this session** (`qa_rules.json` aliases; unknown ones are named and not reasoned about) → per-question
  graph → prune to the food → tag → condition paths (`graph.py`) → verdict (`check_suitability`) → NGQA-style facts with
  amounts and thresholds → **one** phrasing call, accepted only if it passes the post-check (no new numbers, foods or
  nutrients; cites real fact ids; names each condition), else the template. Out-of-scope (medicines, doses, symptoms,
  diagnoses, allergies), general advice, intro, unknown-food and no-condition replies are fixed texts with no model call.
  Every answer ends with the fixed disclaimer line.
- **Rules** (`foodpath/data/nutrition/qa_rules.json`): the spec's thresholds and condition/diet requirements (NG-Router
  App. B Tables 5 and 7), each row with its source; opioid misuse and health-indicator thresholds are excluded.
- **Privacy**: the graph exists only in memory for one question. Metrics carry the question type, verdict, node counts,
  latency and template use, never the question, foods or conditions (`test_logs_and_metrics_never_carry_...`).
- **Offline evals**: `python -m eval.nutrition_qa.run` (see `eval/nutrition_qa/README.md`).

## Site data pipeline

```mermaid
flowchart LR
    raw["raw/*.csv<br/>(211-style export)"] --> conv["ingestion/convert.py<br/>(or s3_handler Lambda)"]
    conv --> file["sites/v&lt;N&gt;.json.gz<br/>+ manifest"]
    conv -- "≤ 5% rows rejected" --> ptr["sites/current pointer"]
    ptr --> repo["S3RefreshingSites<br/>(in each API instance)"]
```

```bash
python -m foodpath.ingestion.convert raw.csv out/ --version v3 [--source "Indiana 211 snapshot"]
```

**Researched areas** (`data/research/<area>/`, first South Bend): providers checked against their own sites, the Food
Bank and city lists, with sources. `foodpath/ingestion/research.py` loads them over a 211 file, replacing the 211 rows
they were matched to (a one-to-one match keeps the 211 id, so saved plans still resolve):

```bash
python -m foodpath.ingestion.research data/research/south-bend data/in211-20261106-geo.json.gz data \
    --version in211-sb-20261109-geo [--geocode]
```

`load_rules.json` in the area folder lists records left out of search and per-record corrections, each with a reason;
the manifest lists replaced rows, rejects, exclusions and records whose status is `unclear`. `local.selfhosted.env`
uses the result. These sites carry extra fields (empty on plain 211 rows):

| Field | Meaning |
|---|---|
| `provider`, `program` | Organization and its service; `name` is "provider – program" |
| `monthly` | `[day, start, end, weeks, months]`: weeks 1–5 or -1 (last), months [] = every month. A search for a weekday matches only if the next such date (today included) is one of the weeks |
| `dates` | `[YYYY-MM-DD, start, end]` one-off events, matched on that date only; a search with no day keeps only those still to come |
| `hours_text`, `hours_note` | Hours as the provider words them; holidays, seasonal changes |
| `foods`, `food_format` | What is handed out, as published; client choice, pre-packed box, hot meal served... |
| `visit_limit`, `zip_limits`, `rules` | "Once every 30 days"; ZIP codes served; who can come and what to bring, in plain words |
| `status`, `confidence`, `sources`, `checked_at`, `website` | `unclear` = not confirmed recently (ranked below confirmed places); the URLs checked and when |

Site coordinates: `scripts/enrich_sites.py` joins the tagged export to the full 211 export (street address, phone,
latitude/longitude) before conversion; each site's `geo_precision` says whether its point is the place itself (`site`,
`address`) or an area centre (`zip`, `town`, `county`: distance only, never a directions target).

OpenTripPlanner (`otp/run.sh fetch|build|serve`): Indiana OpenStreetMap plus every current Indiana transit timetable
from the Mobility Database (`scripts/otp_fetch_gtfs.py`, which drops expired feeds; hand-downloaded feeds such as
IndyGo's go in `otp/extra/`). Rebuild when timetables change.

Rows failing validation are rejected, never silently fixed. The `current` pointer moves only if at most 5% of rows
were rejected. Each plan records the `site_data_version` it was built from.

---

## API reference

`GET /` lists every endpoint. Interactive docs at `/docs` when `ENABLE_DOCS=1` (on in `local.env`).

| Method & path | Auth | Purpose |
|---|---|---|
| `POST /api/turn` | optional | Send one message; SSE response (below) |
| `GET /api/sites`, `GET /api/sites/{id}` | none | Direct site search / lookup |
| `GET /api/vocabulary` | none | Categories, counties, field names |
| `GET /api/me`, `PUT /api/me` | user | Profile: language, consents (`history`, `health`, `location`), prefs, health status, home location |
| `GET /api/plans`, `POST /api/plans`, `DELETE /api/plans/{id}` | user | Saved plans |
| `GET /api/history`, `DELETE /api/history`, `DELETE /api/history/{id}` | user | Finished searches (with the history consent), newest first, paged by `cursor` |
| `DELETE /api/account` | user | Deletes all user data and the Cognito identity |
| `POST /api/auth/login` | none | Local runs only (404 when deployed; sign-in goes through Cognito) |
| `GET /api/admin/overview` | admin | Today's turns and spend vs. caps, adapters, engine config |
| `GET /api/admin/users` | admin | User ids, sign-up time, language (paged); never health, location or contact details |
| `GET /api/admin/sessions/{id}` | admin | Session metadata only, never conversation text |
| `GET /api/health` | none | Liveness + site data version |

Admins are members of the Cognito group `ADMIN_GROUP` (default `admin`); locally, the `ADMIN_USERNAME` account.

**Registered users only (for now).** With `REQUIRE_SIGN_IN=1` (set when deployed and in `local.env`) the endpoints
marked "optional"/"none" above, except `/api/health` and the local login, also return 401 without a token, so guests
cannot chat or search. Cognito self-sign-up is off: accounts are created by an admin (`infra/scripts/create-user.sh`).
Opening to the public later is a redeploy with `-c requireSignIn=false -c selfSignUp=true`.

### `/api/turn` stream

`POST /api/turn {"session_id"?: 32 hex chars, "text": str}` → `text/event-stream`

| Event | Data |
|---|---|
| `session` | `{session_id, trace_id}` (always first) |
| `status` | `{stage: intake\|search\|repair\|nutrition, text}` |
| `question` | `{text, reason, fields: [field keys], qid, options}` (`qid: "nutrition_food"`: which food was meant; reply with its number or name) |
| `plan` | `{plan: {items: [{need_id, category, site \| null, program, note}], message, site_data_version, complete}}` |
| `answer` | `{text, sources: [{name, url}], follow_ups: [{text}], question_type, verdict}` (nutrition questions) |
| `error` | `{code: model_unavailable\|invalid_model_output\|unresolved\|conflict\|internal, message}`; state not saved, safe to retry |

HTTP errors before streaming starts: 401 invalid token, 403 conversation owned by another account, 413 message too
long, 429 rate limit / daily cap / turn already in flight, 503 spend pause. The schema was written without
`src/api/types.ts`; align it there.

---

## Privacy, limits and cost controls

- **Health data.** Eligibility values that reveal health (`disability`, `medicaid`, `pregnant`, `uninsured`) are split
  out of saved plans and stored encrypted (KMS envelope encryption, bound to user id + field). `GET /api/plans` omits
  them unless `include_health=true`.
- **Consent.** Health status and home location (`PUT /api/me`) are stored, encrypted, only when `consents.health` /
  `consents.location` is true; withdrawing a consent deletes that data. With `consents.history` each finished chat adds
  a history entry (needs, recommended sites, filters; never conversation text), kept `HISTORY_DAYS`; withdrawing it
  deletes the history. Guests store nothing beyond the 24-hour conversation state. Granted consents keep the time
  they were first given.
- **Metrics and admin views** carry numbers, stage names and IDs only, never message text or health values.
- **Admission order** (`app/limits.py`): per-session rate → spend pause → global daily cap → turn lock. Per-session
  checks come first so one noisy session cannot burn everyone's daily allowance.
- **Spend circuit breaker.** Token spend is priced and summed per UTC day. Above `SPEND_ECONOMY_USD_DAY` the engine
  switches to *economy* config (fewer samples, greedy-only receivers and retriever); above `SPEND_PAUSE_USD_DAY` new
  turns get 503 until the next day.

---

## Testing

```bash
.venv/bin/pytest -q
```

| Suite | Covers |
|---|---|
| `tests/core/` | Parsing, grounding and controller, sites and ingestion, full turns with the fake model |
| `tests/contract/` | Every store adapter against the same contract (memory, DynamoDB via moto, and Postgres when `FOODPATH_TEST_PG_DSN` names a throwaway database); the Data API executor against a stub; container wiring; that `core/` imports no I/O libraries |
| `tests/api/` | HTTP/SSE behaviour, auth, limits, local admin |

---

## Status

Done: design sections 5.1–5.5, 6.1, 6.3, 7 (app side), 10 (core, contract, API/security suites), and section 12
issues 1 (document/eligibility grounding), 2 (validated question wording with template fallback), 3 (one retry when
every draw is invalid).

Not done yet:

- **Remaining v2 adapters** (PostGIS sites with two-stage search, Postgres/Redis sessions, Redis quota): the
  container rejects those selectors with a clear error. **tests/eval** and **tests/load**. (Postgres users, plans and
  history are done; the CDK app is in `infra/`, deploy guide `infra/README.md`.)
- The Postgres adapters have not yet run against a real database here: run the contract suite with
  `FOODPATH_TEST_PG_DSN` (Docker Postgres 16) or against the deployed Aurora before relying on them.
- **Knowledge answers** (`AnswerEvent`, `knowledge.py`): there is no knowledge corpus yet, so every turn ends in a
  question or a plan.
- **Group priors** (`EngineConfig.field_priors`) default to 0.5. The research estimated them from the HoosierHelp
  training specs (`HoosierWorkflow._group_priors`); recompute and set them before an accuracy run.
- The research path where the retriever itself requests a fallback (`ask_user_fallback`) is not ported; repair runs
  through the relaxation diagnosis only (the fan-out configuration's normal path).
- The demo site data is fictional; real Indiana 211 data is design open question 3.
