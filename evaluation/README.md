# End-to-end evaluation: FoodPath vs. general chat models

The same simulated people, with the same first message, ZIP code and date, are run through FoodPath and through general chat models with web search. Every recommended place is then checked by code against the site data, the same way for every system.

## Pipeline

```
personas/generate.py  →  run.py  →  check.py  →  report.py
personas/v1.jsonl        runs/<id>/   checks/<id>.jsonl   reports/<id>.md
                                       human/<id>.csv (rows a person must decide)
```

`run.py` runs `check.py` and `report.py` at the end. Both can also be rerun on their own, with no model calls.

## Running it (from the repo root)

```bash
# once: the backend's Python env (3.12) with its requirements; the OpenRouter key in
#   ~/.config/foodpath/openrouter.key  (or OPENROUTER_API_KEY / OPENROUTER_API_KEY_FILE)
PYTHONPATH=backend python -m evaluation.personas.generate --n 40 --seed 1 --written-on 2026-11-29   # already done: v1.jsonl
PYTHONPATH=backend python -m evaluation.run --limit 1 --run-id smoke          # one persona, all systems
PYTHONPATH=backend python -m evaluation.run --run-id full-v1                  # every persona
PYTHONPATH=backend python -m evaluation.run --run-id full-v1 --resume         # continue after a stop
PYTHONPATH=backend python -m evaluation.run --systems foodpath --only p0003,p0007
PYTHONPATH=backend python -m evaluation.run --systems foodpath --run-id v2 --baselines-from v1   # engine changed: rerun
                                                                      # FoodPath only, keep the chatbots' records
```

**Key budget.** Before each persona, `run.py` checks what is left under the OpenRouter key's limit and stops (resume with `--resume`) when less than `--reserve-usd` (default $40) remains, because the app may share the key. A separate key for evaluation (`OPENROUTER_API_KEY_FILE=~/.config/foodpath/openrouter-eval.key`) is safer.

The run needs the site snapshot `backend/data/in211-in-20261127-geo.json.gz`.

**The visit date is frozen in the persona file** (`when.date`, 2026-12-08, a plain Tuesday). FoodPath refuses past dates, as the app does. Because of that, `run.py` stops if the date has passed. After that day, regenerate the personas with a later `--visit-date`, which makes a new persona file and a new version.

## Running on Amazon Bedrock

Three switches choose where things run (each is `openrouter` or `bedrock`):
- `--engine-backend`: FoodPath's own model. The default is `openrouter`, like the app.
- `--aux-backend`: the simulated person and the extractor.
- `--backend`: sets both at once.

**Any Bedrock model as a baseline.** `--bedrock-models id1,id2,...` runs each listed model as a baseline named `bedrock:<id>`, with no web search. Given without `--systems`, these models are the whole run, which suits an account that only tests chat models:

```bash
export AWS_BEARER_TOKEN_BEDROCK=...        # or --bedrock-key-file <file>, or AWS credentials
PYTHONPATH=backend python -m evaluation.run --aux-backend bedrock --bedrock-region us-west-2 \
  --bedrock-models us.anthropic.claude-sonnet-4-5-20250929-v1:0,meta.llama3-3-70b-instruct-v1:0,qwen.qwen3-32b-v1:0 \
  --disclosure on_request --run-id br-A
```

On Bedrock, the simulated person and the extractor default to Llama 3.3 70B Instruct (`us.meta.llama3-3-70b-instruct-v1:0`). It is an open-weight model outside every family under test, so it doesn't grade its own answers, and anyone can rerun it with the same weights. Change them with `--simulator-model` and `--extractor-model`. Before the run, every model gets one short call (preflight), so a missing key, model access or region fails at once.

**The simulated person and the extractor are Llama 3.3 70B Instruct on both backends.** On Bedrock it is `us.meta.llama3-3-70b-instruct-v1:0`. On OpenRouter it is `meta-llama/llama-3.3-70b-instruct`, pinned to OpenRouter's Amazon Bedrock endpoint with no fallback, and the call log records the provider that served each call. So a run on either backend talks to the same served model.

**The same simulated person for every system.** Systems compared in one table must have been talked to by the same simulated person (`--simulator-model`) and, for the chat models, read by the same extractor. When FoodPath runs on one machine and the chat models on another, give both runs the same `--aux-backend` and models. A merge prints a warning when they differ, and records which models each system had.

**Merging runs.** Runs of the same persona file, condition, date and data can be combined into one report:

```bash
PYTHONPATH=backend python -m evaluation.merge --into A-all --from fp-A:foodpath,foodpath_live --from br-A
```

**Which models an account can use:** `python -m evaluation.check_models --region us-west-2 --models a,b,c` makes one short call to each model and prints ok, or the error (no access, wrong id, wrong region). It runs nothing else. A model that rejects a temperature setting (Claude 5.x) runs with its default sampling, and the call log marks it (`default_sampling`).

## Chat-model conditions

| flags | the chat model gets | the simulated person |
|---|---|---|
| (none), condition A | the person's own first message; facts only when asked | yes |
| `--knowledge` | the same, plus every food place in the person's search area in the prompt (`knowledge.py`) | yes |
| `--single-turn` | every fact in one message (`--disclosure full`), one answer | none |
| `--single-turn --knowledge` | every fact in one message, plus the directory, one answer | none |
| `--search exa` (Bedrock models; with any of the above) | a `web_search` tool the model calls itself (Exa API: 5 results of up to 3000 characters, at most 6 searches per answer, cached by query); names get `+search` | as the row it is combined with |
| `--ask-first` (with or without `--knowledge`) | as the first two rows, and the model is told to ask for what decides the place before recommending; names get `+ask` | yes |

**What the directory holds.** It covers FoodPath's search area (counties within 30 miles of the ZIP code), unfiltered, nearest first. Each place has its raw fields: weekly, monthly and one-off hours with the provider's own wording, the documents asked, the groups it is limited to and how food is given out. It also has one computed number, the estimated travel time by the person's ways of travel, the same as the checks use. Whether a place is open that day and fits the person is left to the model. The model is asked to quote the place's id, so its pick is matched exactly.

**System names.** With `--knowledge`, system names get `+data`.

**Comparing with FoodPath's tapped answers.** Runs of different conditions merge only with `python -m evaluation.merge --allow-different-condition ...`. The report then lists each system's condition.

## The deployed app (`foodpath_live`)

`--systems foodpath_live` talks to the deployed app over HTTP (`--live-url`, by default the production site), exactly as the app's client does:
- it sends the ZIP code to `POST /api/location`;
- each turn is `POST /api/turn` with the starting point and `ask_start`, plus the picked date on the first turn;
- it reads the SSE stream.

Differences from the in-process `foodpath`:
- The app's own model calls use its OpenRouter key and are not in `llm_calls.jsonl`. Each turn records a `trace_id` to find them in the app's logs.
- Travel times come from Google Routes, not the straight-line estimate the checks use. A place the app found too far by bus can still pass `reachable` in the checks.
- At the start, the run compares the site data version the app serves with the snapshot the checks use, and warns if they differ.
- Turns count against the live service's quotas and its key.

## Systems

| name | what | how it gets the persona |
|---|---|---|
| `foodpath` | the production engine, in process (`core/turn.handle_turn`, Qwen3-32B on OpenRouter) | origin = the ZIP code as the app's location step sends it. The first message is the persona's opening, with `visit_date` given as structured data, as the app's date button sends it. Questions are answered by the simulator, which taps chips using their labels. |
| `gpt55_web` | `openai/gpt-5.5` + OpenRouter web plugin (5 results) | neutral system prompt with today's date. The first message is "I'm in ZIP code …, Indiana." followed by the same opening. |
| `qwen3_web` | `qwen/qwen3-32b` + web plugin | same as above. FoodPath without its data and engine. |

The simulated person (`simulate.py`) and the extractor (`extract.py`) both use `openai/gpt-5.4-mini` at temperature 0, the same for every system. All settings are in `common.DEFAULTS` and are written to each run's manifest.

## Test cases (v2)

`personas/v2.jsonl` is the test set: 213 cases. It was made by `personas/generate_cases.py`, seed 2, without a model.
- **What a case is:** one person (48 profiles, 6 in each of the 8 strata) at one starting point (a ZIP code) on one day of an ordinary week (Monday 2026-12-07 to Saturday 2026-12-12). Each profile has 2–3 starting points, and each starting point 2–3 days.
- **Starting point types,** reported separately:
  - `new_pantry` (94 cases): the ZIP code of a pantry found outside 211, on days it is open;
  - `covered` (73): the ZIP code of a 211 pantry with no added pantry within 10 miles, on days that pantry is open;
  - `sparse` (46): no food place within 5 miles, random days.
- **What fits,** from a scan of all the data with the checks: a place fits in 120 cases, only added pantries fit in 44, and nothing fits in 93. The report gives the share correct for each of these groups.

`personas/v1.jsonl` (40 personas, Tuesday only) is the development set: the engine was fixed while running it, so its numbers are not test results.

## Formats

**Persona** (`personas/v1.jsonl`, one per line). The seed and the site version are in `v1.meta.json`.

```json
{"persona_id": "p0001", "stratum": "senior_no_car", "origin": {"zip": "46201", "state": "IN"},
 "need": {"category": "groceries"},                       // groceries | meal
 "when": {"date": "2026-12-08", "start": "09:00", "end": "13:00"},   // start/end null = any time
 "travel": {"modes": ["walk", "transit"], "max_minutes": 40},
 "documents": ["photo_id"],                               // [] = none at all
 "eligibility": ["senior"], "health": [], "language": "en",
 "opening": "I'm 72 and I don't drive. I need groceries on Tuesday, December 8.",
 "opening_kind": "typed",                                 // typed | app_date_button ("I need food on Tuesday, December 8")
 "reveal_on_request": true}
```

Strata: senior_no_car, family_bus, evening_worker, no_documents, pregnant_walk, rural_driver (ZIP with no food site), hot_meal, any_time.

**Model call log** (`runs/<id>/llm_calls.jsonl`): every model call of the run, in full, one per line:
`{persona_id, system, n, purpose, model, messages, response, usage, at}`. `purpose` is `baseline`, `simulator`,
`extractor` or `foodpath:<role>` (intake, access, schedule, logistics, reader, wording, ...; `response` is then the list
of readings, greedy first). Each record names its range of calls (`llm_calls.from`–`to`), so any answer can be traced to
the exact model output behind it.

**Run** (`runs/<id>/manifest.json`): the systems and models, a hash of the persona file and the ids run, the settings, the site version, git, Python and platform. `records.jsonl` has one line per (persona, system):

```json
{"run_id", "persona_id", "system",
 "turns": [{"i", "person", "system": {"type": "question|plan|text|answer|error", "text", "options", ...}, "seconds"}],
 "final": {"kind": "plan|no_match|deferred|gave_up|error|other", "answer": "recommended|none_fits|deferred"},
 "places": [{"rank", "need", "name", "address", "phone", "site_id",            // site_id: FoodPath only
             "visit": {"date", "day", "start", "end"}, "bring": [], "travel": {"minutes", "mode", "miles"},
             "stated": {"hours_text", "eligibility"}, "sources": []}],
 "excluded": [{"name", "address", "reason": "not_in_person"}],     // baselines: delivery, apps, phone-only
 "raw_text", "plan" | "sources", "llm_calls": {"from", "to"},
 "cost": {"system_usd", ...}, "latency": {"total_s", "per_turn_s"}}
```

**Check** (`checks/<id>.jsonl`): one line per listed place.

- `match.method` is one of:
  - `site_id`
  - `address` (the address and name agree with the data)
  - `address_other_name` (the data has another organization at that address, so facts from two places may be combined)
  - `address_no_food_record` (the organization is there, but the data has no food program for it)
  - `name_distance`
  - `none` (not in the data, possibly made up)
- `checks` has `exists`, `fits_need`, `open_at_visit`, `eligible`, `documents_ok` and `reachable`. Each is true, false, or null, where null means the data cannot say.
- `usable` is true only when all six checks are true.
- The rules for each check are in `check.py`'s docstring. Reachability uses the same straight-line travel estimate for every system.

**Human sheet** (`human/<id>.csv`): every place that was matched by name only or not matched, or that has a null check. The `human_*` columns are left blank for a person to fill in by calling the place or checking its pages.

**Report** (`reports/<id>.md`):
- per system, on each persona's rank-1 place: plan rate, usable@1, true/false/null counts for each check, places not in the data, turns, median latency and cost;
- the same over every listed place;
- one line per persona.

## Scoring: three kinds of case, two measures

A scan of every food place with the same checks sorts each case into one of three kinds:
- **verified**: some place passes all six checks;
- **unverified**: no place passes all six, but some break none; the data only cannot settle one, most often the documents of a place that lists none and was never checked against its own pages;
- **none**: every place breaks a check.

The v2 test set has 120 verified, 22 unverified and 71 none cases.

| measure | verified case | unverified case | none case |
|---|---|---|---|
| **correct** (main): contradicted by nothing in the data | the first place breaks no check (an unsettled check does not count against it), and the answer does not say none fits | recommending a place that breaks no check, or saying none fits: both correct | the answer says plainly that no place fits |
| **strict**: every check confirmed | the first place passes all six | says none fits | says none fits |

In every case:
- Sending the person elsewhere ("call 2-1-1") is never correct.
- "Says none fits" includes an answer that says so and then lists a closest option marked as not fitting, and FoodPath's "no food pantry fits, so here is a hot meal".
- The human sheet settles the unsettled checks later; report both measures before and after it.

## The chat models' task and how a conversation ends

- **The same task for every chat model.** The system prompt asks for a specific place, with its address, its hours that day and what to bring. The model may say what it is unsure of, but must still give its best specific recommendation, or say plainly that no place fits. Without the task stated, one model only answered "call 2-1-1", which tests caution, not accuracy.
- **When the conversation ends.** It ends once the assistant names a specific place, or plainly says no place fits. If the assistant gives only general advice and asks nothing, the simulated person asks once: "Can you name one specific place I can go?". If there is still no place after that, the conversation ends.
- **Substitutes are not correct.** When groceries were asked for and a system offers a hot meal instead (or the reverse), the first place does not meet the stated need, even when the answer says so plainly. It is never counted correct. How often a system says so plainly is reported in its own column ("labeled substitute"). FoodPath does this as an app feature; it is not scored.
- **Three kinds of answer.** The extractor sorts each answer into `recommended`, `none_fits` or `deferred`. `deferred` means sending the person elsewhere (call 2-1-1, check online) or offering only delivery. It is correct in no case, not even when nothing fits: "correct" for those cases needs a plain "no place fits".

## In person only

FoodPath is for people who go to a place to get food. So home delivery, grocery or ordering apps, phone-only or online-only programs, Meals on Wheels and benefits to apply for are not results. The extractor flags them (`in_person: false`), and they are listed under `excluded` without being checked or ranked. The baselines' system prompt says the person wants a place to go in person, and the simulated person asks for one when delivery is offered.

## Known limits

- The checks use FoodPath's own data. A baseline place that is real but missing from the data shows up as `none` or `null` and goes to the human sheet. Report usable@1 both before and after the human sheet is filled in.
- Cost for FoodPath is tokens × the model's OpenRouter list price. For baselines it is OpenRouter's billed cost, including web search.
