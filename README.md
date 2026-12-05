# FoodPath

FoodPath is a chat assistant that helps a person find food assistance near them in Indiana. The person describes what
they need in plain language. FoodPath asks a clarifying question only when the answer would change which place it
recommends, checks each candidate place against verified site data (hours on the visit date, documents, eligible
groups, travel time), and returns a plan: one recommended place per need.

## Repository layout

| Folder | What it is |
|---|---|
| `backend/` | Python API and reasoning engine (`foodpath/`), site data pipeline (`foodpath/ingestion/`), AWS CDK deployment (`infra/`), tests. See `backend/README.md`. |
| `frontend/` | The FoodPath web app (React + Vite), also wrapped as the iOS app with Capacitor. See `frontend/README.md`. |
| `cms-frontend/` | Inventory CMS where pantry staff publish what food they have. See `cms-frontend/README.md`. |
| `evaluation/` | End-to-end evaluation against general chat models: test cases, simulated user, checks, reports. See `evaluation/README.md` and `RUN_EVAL.md`. |
| `design.md`, `backend-design.md`, `index.html` | Product and backend design, and the visual prototype the app was built from. |

## Quick start (local, no cloud account)

```bash
# backend: fake model, in-memory stores, ten fictional demo sites
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q
.venv/bin/python -m foodpath.app.local          # http://127.0.0.1:8080

# frontend, in another shell
cd frontend && npm install && npm run dev:live  # sign in with a user from backend/local.env
```

## Reproducing the paper's evaluation numbers

The test set is 218 untyped cases (`evaluation/personas/v2-all.jsonl`) and 436 typed cases
(`evaluation/personas/v2-typed-all.jsonl`). Rebuilding the numbers needs no model calls:

```bash
tar -xzf foodpath-eval-runs.tar.gz -C evaluation     # run logs, from the GitHub release
PYTHONPATH=backend python -m evaluation.paper_numbers  # -> evaluation/reports/paper-numbers.md
```

Rerunning the conversations themselves needs Amazon Bedrock (or OpenRouter) access and costs money; the exact
commands are in `evaluation/COMMANDS.md`, the options in `evaluation/README.md`.

## Data

The Indiana directory FoodPath searches is built from Indiana 211 records, which we cannot redistribute, so no
Indiana site snapshot is included. The pipeline that builds and enriches one (`backend/foodpath/ingestion/`) is.
What is included:
- `backend/data/demo_sites.*`: fictional sites; local runs and tests use these.
- `backend/data/geo/zcta_centroids.json.gz`: ZIP code centroids.
- `evaluation/`: test cases, check results and reports. `evaluation.paper_numbers` rebuilds every reported number
  from these and the run logs; rerunning the checks (`evaluation.check`) needs a site snapshot.

## License

MIT (see `LICENSE`). Indiana 211 data is not included and is not covered by this license.
