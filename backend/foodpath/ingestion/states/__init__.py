"""Food pantry data for one state at a time: `python -m foodpath.ingestion.states <CODE> <step>` (see __main__.py).

    config.py        one entry per state (sources, time zone, regional food banks)
    sources/         one adapter per source format -> records.RawRecord (211 printouts, OpenStreetMap, ...)
    records.py       the shared record, normalizers for matching, and 211's short hours parser
    join.py          step 2: geocode, match across sources, cross-check, build the base sites file
Step 3 (enrich) reuses ingestion/statewide.py (inventory, merge) and ingestion/pantry_pages.py (search + save pages)."""
