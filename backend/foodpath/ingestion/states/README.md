# State food pantry pipeline

Input: a two-letter state code and the state's 211 food listings as a CSV. Output: a reviewed, enriched sites file
(`backend/data/<st>211-<date>-geo-enriched.json.gz`) in the format the app reads.

Run from `backend/` (`PYTHONPATH=. ../.venv312/bin/python -m foodpath.ingestion.states ...`):

| Step | Command | What it does |
|---|---|---|
| 1. Pull | `WA pull --csv wa211.csv` | Reads the 211 CSV, and pulls OpenStreetMap's food banks in the state to cross-check it (`--no-osm` to skip). The CSV path is remembered. |
| 2. Join | `WA join` | Geocodes every record (US Census; ZIP-code centre as a fallback), keeps the state's, matches places across sources (same phone, same street address, or nearby with a similar name), cross-checks phone / website / address / hours, and writes the base sites file. |
| 3a. Inventory | `WA inventory` | Lists what each place lacks (documents, food hours, foods) and splits them into batches; writes the research briefs with the state's food banks. |
| 3b. Fetch | `WA fetch` | Searches the web for each place (OpenRouter web search, about $0.045 a place) and saves its pages. |
| 3c. Read | (LLM agents) | One agent per batch reads the saved pages into `results/<batch>.json`, following `READ_BRIEF.md`. No web access. |
| 3d. Merge | `WA merge` | Lays the findings over the base file. Every value's quote must appear in its saved page, or it is dropped. |
| | `WA status` | Where the state is. |
| | `WA all --csv wa211.csv` | Steps 1 to 3b in one go. |

Everything for a state is in `backend/data/research/<state>/`:
- `raw/`: the pulls and the geocode cache, so reruns are offline.
- `join_report.json`: matches, conflicts, places only another source lists, places out of state, places without a point.
- `inventory.json`, `batches/`, `pages/`, `results/`, the two briefs.
- `pipeline.json`: which file each step made.

## The 211 CSV

Columns are matched by name, ignoring case and spacing (full list in `sources/csv211.py`):
- **Agency:** `agency`, "Organization Name", `agency_name`, …
- **Site:** `site`, "Location Name", …
- **Program:** `program`, "Service Name", …
- **Address:** `address`, "Address 1", "Street Address", … The whole line ("1 Main St, Olympia, WA 98501") also works.
- **Address details:** `city`, `state`, `zip` / "Postal Code".
- **Contact:** `phone`, `email`, `website`.
- **Hours:** `hours`, "Hours of Operation", "Schedule", …
- **Optional:** `lat` and `lon`, and `id`.

Only a name, and an address or city, are required. Unused columns are listed in the pull report.

The standard header that converters write is:
`id,agency,site,program,address,city,state,zip,phone,email,website,hours,lat,lon`.

**When a 211 gives PDFs:**
- **Washington:** `sources/wa211_pdf.py` turns search.wa211.org printouts into that CSV:
  `python -m foodpath.ingestion.states.sources.wa211_pdf PDF_FOLDER OUT.csv`.
- **Other 211s on the same search platform:** the converter should work as is.
- **Another format:** write a converter that outputs the standard header.

## Adding a state

Nothing is needed beyond the CSV: any state code works, and its name and time zone come from `config.py`. To make
the research better, add the state's regional food banks and guides to `config.EXTRAS`.

## What this does not do yet

The app itself still serves Indiana only. It uses Indiana's time zone, ZIP and town gazetteer, location lookup, map
bounds and wording. A state's sites file is ready to load, but showing it needs multi-state support in the app.
