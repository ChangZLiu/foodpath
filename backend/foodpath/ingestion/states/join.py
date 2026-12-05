"""Step 2: geocode every source's records, keep the state's, match them across sources, cross-check what they say, and
build the state's base sites file (the same Site records the app reads), with a report of everything decided.

211 is the primary source: one site per 211 food service. Another source's place matches a 211 place on the same phone
number, the same normalized street address, or a point within NEAR_M with a similar name. Matched places are
cross-checked (phone, website, address, hours) and each disagreement is listed in the report, not silently resolved.
A place only another source lists is added with status "unclear" and low confidence, so step 3's research confirms or
drops it. Nothing here is guessed: a record that cannot be placed in the state is listed, not loaded."""
from __future__ import annotations

import json
import math
import re
import time
from collections import defaultdict
from pathlib import Path

from foodpath.core.models import Site

from .config import FIPS as _STATE_FIPS
from .config import StateConfig
from .records import RawRecord, address_key, name_similarity, name_tokens, parse_hours, phone_key, site_url

CENSUS = "https://geocoding.geo.census.gov/geocoder/geographies/"
NEAR_M = 150.0
SAME_SPOT_M = 40.0
FOOD = "Food Assistance"


def meters(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(h))


# ----- geocoding (US Census: every state, and it names the county) -----
def _census(client, path: str, params: dict) -> dict | None:
    try:
        r = client.get(CENSUS + path, params={"benchmark": "Public_AR_Current", "vintage": "Current_Current",
                                              "layers": "Counties", "format": "json", **params})
        r.raise_for_status()
        return r.json().get("result")
    except Exception:          # noqa: BLE001 - a failed lookup leaves the record unplaced (listed in the report)
        return None


def geocode(records: list[RawRecord], cache_path: Path, online: bool = True) -> None:
    """Sets lat/lon, county and the matched state/ZIP on each record (extra["geo"]); cached by address or point."""
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    client = None
    if online:
        import httpx
        client = httpx.Client(timeout=20, headers={"User-Agent": "FoodPath/1.0 (food assistance finder)"})
    try:
        for r in records:
            if r.lat is not None and r.extra.get("county"):     # already placed (e.g. a site the app already has)
                r.extra["geo"] = {"lat": r.lat, "lon": r.lon, "state": r.state, "zip": r.zipcode,
                                  "county": r.extra["county"].title(), "precision": "site"}
                continue
            if r.address and r.zipcode or r.address and r.city:
                key = f"a|{r.address}, {r.city}, {r.state} {r.zipcode}".strip()
            elif r.lat is not None:
                key = f"p|{r.lat:.6f},{r.lon:.6f}"
            else:
                continue
            if key not in cache and client is not None:
                if key.startswith("a|"):
                    res = _census(client, "onelineaddress", {"address": key[2:]})
                    m = (res or {}).get("addressMatches") or []
                    if not m and "," in r.address:     # "151 Corey Street, Booster club": the street line alone
                        res = _census(client, "onelineaddress", {"address": f"{r.address.split(',')[0]}, {r.city}, {r.state} {r.zipcode}"})
                        m = (res or {}).get("addressMatches") or []
                    cache[key] = ({"lat": round(m[0]["coordinates"]["y"], 6), "lon": round(m[0]["coordinates"]["x"], 6),
                                   "state": m[0].get("addressComponents", {}).get("state", ""),
                                   "zip": m[0].get("addressComponents", {}).get("zip", ""),
                                   "county": ((m[0].get("geographies") or {}).get("Counties") or [{}])[0].get("BASENAME", ""),
                                   "precision": "address", "matched": m[0].get("matchedAddress", "")} if m else None)
                else:
                    res = _census(client, "coordinates", {"x": r.lon, "y": r.lat})
                    c = ((res or {}).get("geographies") or {}).get("Counties") or []
                    cache[key] = ({"lat": r.lat, "lon": r.lon, "state": _STATE_FIPS.get(c[0].get("STATE", ""), ""),
                                   "zip": r.zipcode, "county": c[0].get("BASENAME", ""), "precision": "site"} if c else None)
                time.sleep(0.15)
            g = cache.get(key)
            if not g and r.zipcode and r.lat is None:   # the ZIP code's centre: for distance and county, not directions
                zkey = f"z|{r.zipcode}"
                if zkey not in cache and client is not None and r.zipcode in _zcta():
                    lat, lon = _zcta()[r.zipcode]
                    res = _census(client, "coordinates", {"x": lon, "y": lat})
                    c = ((res or {}).get("geographies") or {}).get("Counties") or []
                    cache[zkey] = ({"lat": lat, "lon": lon, "state": _STATE_FIPS.get(c[0].get("STATE", ""), r.state),
                                    "zip": r.zipcode, "county": c[0].get("BASENAME", ""), "precision": "zip"} if c else None)
                g = cache.get(zkey)
            if g:
                r.extra["geo"] = g
                r.lat, r.lon = g["lat"], g["lon"]
    finally:
        if client is not None:
            client.close()
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=0, sort_keys=True))




_ZCTA: dict = {}


def _zcta() -> dict:
    """ZIP code (ZCTA) -> [lat, lon] centre, from the Census 2020 Gazetteer (data/geo/zcta_centroids.json.gz)."""
    if not _ZCTA:
        p = Path(__file__).resolve().parents[3] / "data" / "geo" / "zcta_centroids.json.gz"
        if p.exists():
            import gzip
            _ZCTA.update(json.loads(gzip.decompress(p.read_bytes())))
    return _ZCTA


def _in_state(r: RawRecord, cfg: StateConfig) -> bool:
    g = r.extra.get("geo") or {}
    return (g.get("state") or r.state or "").upper() == cfg.code


# ----- matching across sources -----
def _match(primary: list[RawRecord], other: RawRecord) -> tuple[list[int], str]:
    """Indexes of the primary records at the place `other` describes, and why ("phone" | "address" | "near")."""
    pk, ak, nt = phone_key(other.phone), address_key(other.address, other.zipcode), name_tokens(other.agency, other.program)
    by = lambda test: [i for i, p in enumerate(primary) if test(p)]     # noqa: E731
    if pk:
        hits = by(lambda p: phone_key(p.phone) == pk)
        if hits:
            return hits, "phone"
    if other.address and ak:
        hits = by(lambda p: p.address and address_key(p.address, p.zipcode) == ak)
        if hits:
            return hits, "address"
    if other.city:                       # same town, clearly the same name ("Akron Food Pantry" / "Akron Community Food Pantry")
        town = other.city.strip().lower()
        hits = by(lambda p: p.city.strip().lower() == town and name_similarity(nt, name_tokens(p.agency, p.site, p.program)) >= 0.6)
        if hits:
            return hits, "name+town"
    if other.lat is not None:
        def near(p: RawRecord) -> bool:
            if p.lat is None:
                return False
            d = meters((p.lat, p.lon), (other.lat, other.lon))
            return d <= SAME_SPOT_M or d <= NEAR_M and name_similarity(nt, name_tokens(p.agency, p.site, p.program)) >= 0.34
        hits = by(near)
        if hits:
            return hits, "near"
    return [], ""


def _domain(url: str) -> str:
    return re.sub(r"^(?:https?://)?(?:www\.)?", "", (url or "").lower()).split("/")[0]


def cross_check(p: RawRecord, o: RawRecord) -> list[dict]:
    out = []
    if phone_key(p.phone) and phone_key(o.phone) and phone_key(p.phone) != phone_key(o.phone):
        out.append({"field": "phone", p.source: p.phone, o.source: o.phone})
    if _domain(p.website) and _domain(o.website) and _domain(p.website) != _domain(o.website):
        out.append({"field": "website", p.source: p.website, o.source: o.website})
    has_number = lambda a: bool(re.match(r"\s*\d", a or ""))     # noqa: E731 - a street with no number says too little
    if has_number(p.address) and has_number(o.address) and \
            address_key(p.address, p.zipcode) != address_key(o.address, o.zipcode or p.zipcode):
        out.append({"field": "address", p.source: f"{p.address}, {p.city} {p.zipcode}", o.source: f"{o.address}, {o.city} {o.zipcode}"})
    if p.hours_text and o.hours_text:
        out.append({"field": "hours", p.source: p.hours_text, o.source: o.hours_text, "note": "compare by hand"})
    return out


# ----- building sites -----
def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def source_name(s: str, cfg: StateConfig) -> str:
    return {"211": f"{cfg.name} 211", "osm": "OpenStreetMap", "search": "web search"}.get(s, s)


def to_site(r: RawRecord, cfg: StateConfig, confirmed_by: list[str]) -> Site:
    g = r.extra.get("geo") or {}
    weekly, monthly = parse_hours(r.hours_text)
    where = r.site or r.agency
    name = r.program if where.lower() in r.program.lower() else f"{where} – {r.program}"
    county = (g.get("county") or "").upper().removesuffix(" COUNTY")
    prefix = cfg.version_prefix
    sid = f"{prefix}-{_slug(r.source_id)}"[:120] if r.source == "211" else f"{prefix}-{r.source}-{_slug(r.source_id)}"[:120]
    return Site(
        site_id=sid, name=name, categories=(FOOD,), counties=(county,) if county else (), city=r.city or "",
        zipcode=(g.get("zip") or r.zipcode or "")[:5], windows=tuple(weekly),
        monthly=tuple((d, s, e, w, ()) for d, s, e, w in monthly), hours_text=r.hours_text,
        address=r.address, phone=r.phone, lat=r.lat, lon=r.lon, geo_precision=g.get("precision", "") if r.lat is not None else "",
        source="; ".join(source_name(s, cfg) for s in dict.fromkeys(confirmed_by)) + ("" if r.source == "211" else " (unconfirmed)"),
        updated_at=time.strftime("%Y-%m-%d"), provider=r.agency, program=r.program,
        website=site_url(r.website), state=cfg.code,
        status="" if r.source == "211" else "unclear", confidence="" if r.source == "211" else "low")


def join(cfg: StateConfig, raw: dict[str, list[RawRecord]], online: bool = True) -> tuple[dict, dict]:
    """(sites file document, report)."""
    primary_name = next(iter(raw))                       # the first source in the config is the primary one (211)
    allrecs = [r for recs in raw.values() for r in recs]
    geocode(allrecs, cfg.research_dir / "raw" / "geocode_cache.json", online)
    report: dict = {"state": cfg.code, "sources": {k: len(v) for k, v in raw.items()}, "out_of_state": [], "unplaced": [],
                    "matches": [], "conflicts": [], "only_in": defaultdict(list)}
    keep: dict[str, list[RawRecord]] = {}
    unplaced_other: list[tuple[str, RawRecord]] = []
    for name, recs in raw.items():
        keep[name] = []
        for r in recs:
            if r.lat is None:
                if name == primary_name and r.state.upper() == cfg.code:
                    keep[name].append(r)          # a 211 record in the state without a point is still a place to list
                else:
                    unplaced_other.append((name, r))
                report["unplaced"].append({"source": name, "id": r.source_id, "name": f"{r.agency} – {r.program}",
                                           "address": f"{r.address}, {r.city} {r.state} {r.zipcode}"})
            elif not _in_state(r, cfg):
                report["out_of_state"].append({"source": name, "id": r.source_id, "name": f"{r.agency} – {r.program}",
                                               "state": (r.extra.get("geo") or {}).get("state") or r.state})
            else:
                keep[name].append(r)
    primary = keep[primary_name]
    confirmed: dict[int, list[str]] = defaultdict(lambda: [primary_name])
    extra_sites: list[RawRecord] = []
    extra_sources: dict[int, set] = {}
    for name, recs in keep.items():
        if name == primary_name:
            continue
        for o in recs:
            hits, why = _match(primary, o)
            if not hits:
                dup, _ = _match(extra_sites, o)          # already a new candidate from another source (or the same one)
                if dup:
                    extra_sources.setdefault(dup[0], set()).add(name)
                    continue
                extra_sites.append(o)
                report["only_in"][name].append({"id": o.source_id, "name": o.program, "address": f"{o.address}, {o.city}"})
                continue
            report["matches"].append({"source": name, "id": o.source_id, "name": o.program, "by": why,
                                      "matches": [primary[i].source_id for i in hits]})
            for i in hits:
                confirmed[i].append(name)
            for c in cross_check(primary[hits[0]], o):
                report["conflicts"].append({"site": primary[hits[0]].source_id, "name": o.program, **c})
    # records with no map point (no street address) from other sources: known places, or new ones that need an address
    known, no_address = 0, []
    for name, o in unplaced_other:
        if _match(primary, o)[0] or _match(extra_sites, o)[0]:
            known += 1
        else:
            no_address.append({"source": name, "id": o.source_id, "name": o.program, "city": o.city, "phone": o.phone,
                               "found_on": o.extra.get("found_on", "")})
    report["unplaced_known"] = known
    report["new_without_address"] = no_address
    label = " + ".join(source_name(n, cfg) for n in raw)
    sites = [to_site(r, cfg, confirmed[i]) for i, r in enumerate(primary)]
    sites += [to_site(o, cfg, [o.source, *sorted(extra_sources.get(i, ()))]) for i, o in enumerate(extra_sites)]
    report["new_candidates"] = len(extra_sites)
    report["new_candidates_by_sources"] = {" + ".join(sorted({o.source, *extra_sources.get(i, ())})): 0 for i, o in enumerate(extra_sites)}
    for i, o in enumerate(extra_sites):
        report["new_candidates_by_sources"][" + ".join(sorted({o.source, *extra_sources.get(i, ())}))] += 1
    seen, unique = set(), []
    for s in sites:                                    # one id per site (two services can share agency, program and ZIP)
        sid, n = s.site_id, 2
        while sid in seen:
            sid, n = f"{s.site_id}-{n}", n + 1
        seen.add(sid)
        unique.append(s if sid == s.site_id else Site.from_dict({**s.to_dict(), "site_id": sid}))
    report["only_in"] = dict(report["only_in"])
    report["confirmed_by_two_sources"] = sum(1 for i in range(len(primary)) if len(set(confirmed[i])) > 1)
    report["sites"] = len(unique)
    report["with_hours"] = sum(1 for s in unique if s.windows or s.monthly)
    version = f"{cfg.version_prefix}-{time.strftime('%Y%m%d')}-geo"
    doc = {"version": version, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "source": label,
           "state": cfg.code, "sites": [s.to_dict() for s in unique]}
    return doc, report
