"""Food pantry data for one state, from its name: pull, join and cross-check, then enrich.

    python -m foodpath.ingestion.states WA pull --csv wa211.csv   # 1. the 211 CSV (+ OpenStreetMap) -> raw/<source>.json
    python -m foodpath.ingestion.states WA join        # 2. geocode, match across sources, cross-check -> data/<version>.json.gz
    python -m foodpath.ingestion.states WA inventory   # 3a. what each pantry lacks -> batches/ (statewide.py)
    python -m foodpath.ingestion.states WA fetch       # 3b. search and save each pantry's pages -> pages/ (pantry_pages.py)
        then read each batch's saved pages into results/<batch>.json (READ_BRIEF.md: LLM agents, no web access)
    python -m foodpath.ingestion.states WA merge       # 3c. quote-checked findings laid over the joined file
    python -m foodpath.ingestion.states WA status      # where the state is
    python -m foodpath.ingestion.states WA all --csv wa211.csv    # pull, join, inventory, fetch (reading and merge follow)

The input is a state code and its 211 CSV (columns: sources/csv211.py; a state whose 211 gives PDFs has a converter
such as sources/wa211_pdf.py). OpenStreetMap is pulled too, to cross-check the 211 list and find places it lacks.

Everything for a state lives in its research folder (config.StateConfig.research_dir); pipeline.json there records the
files each step made, so the next step reads the right ones. Sources are adapters in sources/ (one per source format);
add a state in config.py."""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from . import config as C
from .records import RawRecord

INDIANA = C.BACKEND / "data" / "research" / "indiana"


def _state_file(cfg: C.StateConfig) -> Path:
    return cfg.research_dir / "pipeline.json"


def _load_state(cfg: C.StateConfig) -> dict:
    p = _state_file(cfg)
    return json.loads(p.read_text()) if p.exists() else {}


def _save_state(cfg: C.StateConfig, **kw) -> dict:
    st = {**_load_state(cfg), **kw, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    cfg.research_dir.mkdir(parents=True, exist_ok=True)
    _state_file(cfg).write_text(json.dumps(st, indent=1))
    return st


# ----- 1. pull -----
def pull(cfg: C.StateConfig, csv_path: str | None, osm: bool = True, refresh: bool = False, discover: bool = False) -> dict:
    """The state's 211 CSV (the input; sources/csv211.py) and, to cross-check it, OpenStreetMap -> raw/<source>.json."""
    st = _load_state(cfg)
    csv_path = csv_path or st.get("csv")
    if not csv_path:
        raise SystemExit("Give the state's 211 CSV: --csv FILE (see foodpath/ingestion/states/sources/csv211.py for columns)")
    raw_dir = cfg.research_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    from .sources import csv211
    report: dict = {}
    jobs = [("211", lambda: csv211.read(csv_path, cfg.code))]
    if osm:
        from .sources import osm as OSM
        jobs.append(("osm", lambda: OSM.read(cfg.code, raw_dir / "osm_overpass.json", refresh)))
    if discover:                                   # one web search per county the 211 data covers
        from .sources import search as SR

        def counties() -> list[str]:
            recs, _ = csv211.read(csv_path, cfg.code)
            return [r.extra.get("county") for r in recs if r.extra.get("county")]
        jobs.append(("search", lambda: SR.read(counties(), cfg.code, cfg.name, raw_dir / "search", refresh)))
    for key, run in jobs:
        try:
            recs, rep = run()
        except (OSError, RuntimeError, ValueError) as e:      # a failed extra source does not stop the 211 pull
            if key == "211":
                raise SystemExit(f"211 CSV: {e}") from None
            report[key] = {"failed": str(e)[:300]}
            print(f"{key}: FAILED ({e}); continuing with the 211 data. Run pull again to retry.", file=sys.stderr)
            continue
        (raw_dir / f"{key}.json").write_text(json.dumps([r.to_dict() for r in recs], indent=0, ensure_ascii=False))
        report[key] = rep
        print(f"{key}: {len(recs)} records" + (f" (unused columns: {', '.join(rep['columns_unused'])})" if rep.get("columns_unused") else ""))
    _save_state(cfg, csv=str(Path(csv_path).resolve()), pulled=report, sources=[k for k, v in report.items() if "failed" not in v])
    return report


def base_csv(cfg: C.StateConfig, sites_file: str) -> Path:
    """An existing sites file's food places as the standard 211 CSV (to look for places it lacks)."""
    from foodpath.ingestion.statewide import _load

    from .sources import csv211
    out = cfg.research_dir / "base211.csv"
    cfg.research_dir.mkdir(parents=True, exist_ok=True)
    recs = csv211.from_sites(_load(sites_file)["sites"], cfg.code)
    csv211.write(recs, out)
    print(f"{len(recs)} food places from {sites_file} -> {out}")
    return out


# ----- 2. join -----
def join(cfg: C.StateConfig, online: bool = True) -> dict:
    from foodpath.adapters.sites_memory import MemorySites
    from foodpath.ingestion.convert import encode

    from .join import join as do_join
    st = _load_state(cfg)
    raw = {k: [RawRecord.from_dict(d) for d in json.loads((cfg.research_dir / "raw" / f"{k}.json").read_text())]
           for k in st.get("sources") or []}
    if not raw:
        raise SystemExit("Nothing pulled yet: run the pull step first.")
    doc, report = do_join(cfg, raw, online)
    blob = encode(doc)
    MemorySites.parse(blob)                                   # the app must be able to load it
    out = C.BACKEND / "data" / f"{doc['version']}.json.gz"
    out.write_bytes(blob)
    (cfg.research_dir / "join_report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    _save_state(cfg, base=str(out.relative_to(C.BACKEND)), base_version=doc["version"])
    print(f"{report['sites']} sites -> {out.name}; {report['confirmed_by_two_sources']} confirmed by two sources, "
          f"{len(report['conflicts'])} conflicts, {sum(len(v) for v in report['only_in'].values())} only in another source, "
          f"{len(report['out_of_state'])} out of state, {len(report['unplaced'])} without a map point")
    return report


# ----- 3. enrich (the Indiana steps, for any state) -----
def briefs(cfg: C.StateConfig) -> None:
    """BRIEF.md / READ_BRIEF.md for this state: Indiana's, with the state's name and food banks."""
    for name in ("BRIEF.md", "READ_BRIEF.md"):
        text = (INDIANA / name).read_text()
        if cfg.code != "IN":
            text = re.sub(r"\(Gleaners, Midwest\s+Food Bank,[^)]*\)", "(" + ", ".join(cfg.food_banks) + ", etc.)", text)
            text = text.replace("Indiana 211", f"{cfg.name} 211").replace("Indiana", cfg.name)
        (cfg.research_dir / name).write_text(text)


def inventory(cfg: C.StateConfig, batch_size: int = 8) -> dict:
    from foodpath.ingestion import statewide as SW
    st = _load_state(cfg)
    base = SW._load(str(C.BACKEND / st["base"]))
    summary = SW.write_inventory(base, cfg.research_dir, batch_size, every_food=True)
    briefs(cfg)
    _save_state(cfg, inventory=summary)
    print(json.dumps({k: summary[k] for k in ("pantries", "have", "need", "to_research")}, indent=1),
          f"\n{len(summary['batches'])} batches")
    return summary


def fetch(cfg: C.StateConfig) -> None:
    from foodpath.ingestion import pantry_pages as PP
    from foodpath.ingestion.statewide import status
    todo = status(cfg.research_dir)["todo"]
    PP.main([str(cfg.research_dir), *todo])


def merge(cfg: C.StateConfig) -> int:
    from foodpath.ingestion import statewide as SW
    st = _load_state(cfg)
    version = f"{st['base_version']}-enriched"
    code = SW.main(["merge", str(cfg.research_dir), str(C.BACKEND / st["base"]), str(C.BACKEND / "data"), "--version", version])
    if code == 0:
        _save_state(cfg, enriched=f"data/{version}.json.gz")
    return code


def show_status(cfg: C.StateConfig) -> None:
    from foodpath.ingestion.statewide import status
    st = _load_state(cfg)
    print(json.dumps({k: v for k, v in st.items() if k != "pulled"}, indent=1))
    if (cfg.research_dir / "batches").exists():
        s = status(cfg.research_dir)
        print(f"batches: {s['batches']}, read: {s['done']}, to read: {len(s['todo'])}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("state", help="two-letter code, e.g. WA")
    p.add_argument("step", choices=["base-csv", "pull", "join", "inventory", "fetch", "merge", "status", "all"])
    p.add_argument("--dir", default="", help="a separate working folder name (data/research/<state>-<dir>)")
    p.add_argument("--from", dest="from_file", help="base-csv: an existing sites file")
    p.add_argument("--discover", action="store_true", help="pull: also search the web county by county for pantries")
    p.add_argument("--csv", help="pull: the state's 211 food listings (remembered for later runs)")
    p.add_argument("--no-osm", action="store_true", help="pull: skip the OpenStreetMap cross-check")
    p.add_argument("--refresh", action="store_true", help="pull: query OpenStreetMap again instead of the cache")
    p.add_argument("--offline", action="store_true", help="join: geocode from the cache only")
    p.add_argument("--batch-size", type=int, default=8)
    a = p.parse_args(argv)
    cfg = C.get(a.state, a.dir)
    if a.step == "base-csv":
        base_csv(cfg, a.from_file)
        return 0
    if a.step in ("pull", "all"):
        pull(cfg, a.csv, not a.no_osm, a.refresh, a.discover)
    if a.step in ("join", "all"):
        join(cfg, not a.offline)
    if a.step in ("inventory", "all"):
        inventory(cfg, a.batch_size)
    if a.step in ("fetch", "all"):
        fetch(cfg)
        if a.step == "all":
            print(f"Next: read each batch's saved pages into {cfg.research_dir / 'results'} (READ_BRIEF.md), then run merge.")
    if a.step == "merge":
        return merge(cfg)
    if a.step == "status":
        show_status(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
