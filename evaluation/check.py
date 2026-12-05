"""Check every recommended place against the site data, the same way for every system (no model calls).

    PYTHONPATH=backend python -m evaluation.check --run <run_id>

Match: FoodPath gives the site_id. A baseline's place is matched by address (house number + street + ZIP or town) when
the name agrees too; an address the data has under another organization's name is "address_other_name" (facts from
two places combined, or the data is out of date: the human sheet decides); the organization at that address with no
food program in the data is "address_no_food_record". Then by name (word overlap >= 0.5) within
30 miles of the person, else not matched ("none": not in the data, possibly made up; human sheet).

Checks, each true / false / null (null = the data cannot say; a person decides in human/<run_id>.csv):
  exists         matched to a site in the data (null when not matched)
  fits_need      groceries asked -> a pantry (not a meal served on site); a hot meal asked -> a meal site
  open_at_visit  open on the persona's date, for at least 30 minutes inside their time window (weekly, monthly
                 "2nd Tuesday" and one-off dates all placed on that date); null when the site lists no hours
  eligible       not limited to a group the person is not in, and not limited to ZIP codes that exclude theirs
  documents_ok   every required document is one they have; null when no requirement is recorded and the site was
                 never checked against its own pages
  reachable      straight-line travel estimate (core/travel.estimate, the same for every system) by their ways of
                 travel within their max minutes; null when the site has no location
usable = all six true. Each persona's rank-1 place is the headline; every listed place is checked too."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
from functools import lru_cache

from evaluation.common import BACKEND, ROOT, read_jsonl, with_fixed, write_jsonl

ADDED = "Found by web search"      # Site.source of the pantries added outside the 211 directory
CHECKS = ("exists", "fits_need", "open_at_visit", "eligible", "documents_ok", "reachable")
MEAL = re.compile(r"\b(meals?|soup kitchen|lunch|dinner|breakfast|supper|hot food|cafe)\b", re.I)
PANTRY = re.compile(r"\b(pantry|pantries|grocer\w*|food bank|mobile food|commodit\w*|csfp|tefap|food boxes?|food distribution|"
                    r"choice|market|food share|cupboard|shelf)\b", re.I)
DOC_ALIAS = {"utility_bill": "proof_of_address", "lease": "proof_of_address"}
STOP = {"the", "of", "and", "inc", "a", "at", "in", "for", "food", "pantry", "church", "center", "st", "saint", "ministries",
        "ministry", "community", "program", "services"}
STREET = {"street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "boulevard": "blvd", "lane": "ln", "court": "ct",
          "place": "pl", "north": "n", "south": "s", "east": "e", "west": "w", "highway": "hwy"}


@lru_cache(maxsize=4)
def load_sites(rel: str):
    from foodpath.core.models import Site
    data = json.loads(gzip.decompress((BACKEND / rel).read_bytes()))
    sites = [Site.from_dict(s) for s in data["sites"]]
    return {s.site_id: s for s in sites}, data["version"]


def _text(v) -> str:
    """A field as text: the extractor sometimes gives a list (two addresses) or null."""
    if isinstance(v, (list, tuple)):
        return "; ".join(_text(x) for x in v if x)
    return "" if v is None else str(v)


def _words(s) -> list[str]:
    return [STREET.get(w, w) for w in re.findall(r"[a-z0-9]+", _text(s).lower())]


def addr_key(addr: str) -> tuple[str, str] | None:
    w = _words(addr)
    for i, x in enumerate(w):
        if x.isdigit() and i + 1 < len(w):
            rest = [y for y in w[i + 1:] if y not in ("n", "s", "e", "w")]
            return (x, rest[0]) if rest else None
    return None


def name_set(name: str) -> set[str]:
    return {w for w in _words(name) if w not in STOP and len(w) > 1}


def zips_in(text) -> set[str]:
    text = _text(text)
    return set(re.findall(r"\b(4[67]\d{3})\b", text or ""))


def match(place: dict, sites: dict, origin_pt) -> tuple[str, object]:
    from foodpath.core.geo import Gazetteer, miles
    if place.get("site_id") and place["site_id"] in sites:
        return "site_id", sites[place["site_id"]]
    g = Gazetteer.default()
    want = name_set(place.get("name", ""))
    ak = addr_key(place.get("address", ""))
    if ak:
        zs, town = zips_in(place["address"]), " ".join(_words(place["address"]))
        same = [s for s in sites.values() if addr_key(s.address) == ak and (not zs or s.zipcode in zs or s.city.lower() in town)]
        named = [s for s in same if want & (name_set(s.name) | name_set(s.provider))]
        food = [s for s in named if "Food Assistance" in s.categories]
        if food:       # the food program at that address, if there are several services there
            return "address", max(food, key=lambda s: len(want & name_set(s.name)))
        if named:      # the organization is there, but the data has no food program for it: the human sheet decides
            return "address_no_food_record", None
        if same:       # a real address, but the data has another organization there: facts from two places combined
            return "address_other_name", None
    best, score = None, 0.0
    if want:
        for s in sites.values():
            have = name_set(s.name) | name_set(s.provider)
            if not have:
                continue
            j = len(want & have) / len(want | have)
            pt = g.site_point(s)
            if j >= 0.5 and j > score and (pt is None or origin_pt is None or miles(origin_pt, pt) <= 30):
                best, score = s, j
    return ("name_distance", best) if best else ("none", None)


def _hm(s) -> int | None:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(s or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def windows_on(site, day) -> list[tuple[int, int]]:
    from foodpath.adapters.sites_memory import _monthly_ok
    from foodpath.core.visit import weekday
    wd = weekday(day)
    out = [(w[1], w[2]) for w in site.windows if w[0] == wd]
    out += [(w[1], w[2]) for w in site.monthly if w[0] == wd and _monthly_ok(w, day)]
    out += [(s, e) for d, s, e in site.dates if d == day.isoformat()]
    return out


def fits_need(site, persona) -> bool | None:
    """Groceries asked: a pantry, not a meal served on site; a meal asked: a meal site. None when the record cannot say."""
    if "Food Assistance" not in site.categories:
        return False
    text = " ".join([site.name, site.program, site.food_format])
    meal = site.food_format == "hot meal served" or bool(MEAL.search(text))
    pantry = bool(PANTRY.search(text)) or site.food_format in ("client choice", "pre-packed box", "drive-thru boxes",
                                                               "groceries delivered", "carryout bag")
    if meal == pantry:
        return None
    return pantry if persona["need"]["category"] == "groceries" else meal


def open_at_visit(site, persona) -> bool | None:
    import datetime as dt
    if not (site.windows or site.monthly or site.dates):
        return None
    day = dt.date.fromisoformat(persona["when"]["date"])
    lo, hi = _hm(persona["when"].get("start")) or 0, _hm(persona["when"].get("end")) or 1440
    for s, e in windows_on(site, day):
        if min(e, hi) - max(s, lo) >= min(30, e - s):
            return True
    return False


def eligible(site, persona) -> bool:
    if site.zip_limits and persona["origin"]["zip"] not in site.zip_limits:
        return False
    return not site.eligibility or bool(set(site.eligibility) & set(persona["eligibility"]))


def documents_ok(site, persona) -> bool | None:
    need = {DOC_ALIAS.get(d, d) for d in site.document_requirements}
    if not need:
        return True if site.checked_at else None
    return need <= set(persona["documents"])


def reachable(site, persona, origin_pt) -> tuple[bool | None, float | None]:
    from foodpath.core.geo import Gazetteer
    from foodpath.core.travel import estimate
    pt = Gazetteer.default().site_point(site)
    if pt is None or origin_pt is None:
        return None, None
    modes = tuple(persona["travel"]["modes"])
    m = estimate(origin_pt, pt, modes).minutes_for(modes)
    return (None, None) if m is None else (m <= persona["travel"]["max_minutes"], m)


def check_place(place, persona, sites, origin_pt) -> dict:
    method, site = match(place, sites, origin_pt)
    if site is None:
        checks = {k: None for k in CHECKS}
        minutes = None
    else:
        ok, minutes = reachable(site, persona, origin_pt)
        checks = {"exists": True, "fits_need": fits_need(site, persona), "open_at_visit": open_at_visit(site, persona),
                  "eligible": eligible(site, persona),
                  "documents_ok": documents_ok(site, persona), "reachable": ok}
    return {"match": {"method": method, "site_id": site.site_id if site else None, "site_name": site.name if site else None},
            "checks": checks, "usable": all(v is True for v in checks.values()),
            "any_false": any(v is False for v in checks.values()), "est_minutes": minutes, "human": None}


def feasible(persona, sites, origin_pt) -> dict:
    """Scan of every food place in the data with the same checks: how many a perfect system could offer (all six
    true), and how many might fit but the data cannot say (none false, some unknown)."""
    full, maybe = [], 0
    for s in sites.values():
        if "Food Assistance" not in s.categories:
            continue
        c = check_place({"site_id": s.site_id, "name": s.name}, persona, sites, origin_pt)
        if c["usable"]:
            full.append(s.site_id)
        elif not c["any_false"]:
            maybe += 1
    added = [k for k in full if sites[k].source.startswith(ADDED)]
    anchor = (persona.get("origin") or {}).get("anchor_site_id")
    return {"usable_sites": len(full), "unknown_sites": maybe, "examples": full[:5],
            "added_usable": len(added), "only_added": bool(full) and len(added) == len(full),
            **({"anchor_usable": anchor in full} if anchor else {})}


def run_checks(run_id: str) -> list[dict]:
    from foodpath.core.geo import Gazetteer
    rd = ROOT / "runs" / run_id
    manifest = json.loads((rd / "manifest.json").read_text())
    sites, version = load_sites(manifest["settings"]["sites"])
    personas = {p["persona_id"]: with_fixed(p) for p in read_jsonl(ROOT / manifest["personas"]["path"])}
    rows, oracle = [], {}
    for rec in read_jsonl(rd / "records.jsonl"):
        p = personas[rec["persona_id"]]
        o = Gazetteer.default().zip_origin(p["origin"]["zip"])
        if p["persona_id"] not in oracle:
            oracle[p["persona_id"]] = feasible(p, sites, (o.lat, o.lon))
        for place in rec["places"]:
            rows.append({"run_id": run_id, "persona_id": p["persona_id"], "system": rec["system"], "rank": place["rank"],
                         "name": _text(place["name"]), "address": _text(place.get("address", "")),
                         "labeled_substitute": bool(place.get("substitute")),
                         **check_place(place, p, sites, (o.lat, o.lon))})
    write_jsonl(ROOT / "checks" / f"{run_id}.jsonl", rows)
    (ROOT / "checks" / f"{run_id}.feasible.json").write_text(json.dumps(oracle, indent=1) + "\n")
    with open(ROOT / "human" / f"{run_id}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["persona_id", "system", "rank", "name", "address", "match", *CHECKS, *(f"human_{k}" for k in CHECKS), "notes"])
        for r in rows:
            if r["match"]["method"] in ("none", "name_distance", "address_other_name", "address_no_food_record") or any(v is None for v in r["checks"].values()):
                w.writerow([r["persona_id"], r["system"], r["rank"], r["name"], r["address"], r["match"]["method"],
                            *["" if r["checks"][k] is None else r["checks"][k] for k in CHECKS], *[""] * len(CHECKS), ""])
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    rows = run_checks(ap.parse_args().run)
    print(f"{len(rows)} places checked")
