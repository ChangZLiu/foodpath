"""Adds map coordinates (and street address and phone) to the tagged HoosierHelp/211 export, for the converter
(foodpath/ingestion/convert.py reads the extra columns address, phone, lat, lon, geo_precision).

The tagged benchmark file keeps only city and ZIP code; the full 211 export (indiana211_resources_deduped.csv) has the
street address, phone and latitude/longitude for the same records (joined on resource_id =
in211-<agency_id>-<site_id>-<service slug>). Each site gets one point and says how good it is (geo_precision):
  site     the 211 record's own coordinates, kept when they are non-zero and within CHECK_MILES of the site's ZIP code
           centre (or, for a ZIP code with no Census area such as a PO box, inside Indiana)
  address  211 gave none (0,0) or implausible ones: the street address geocoded by the US Census Bureau (--geocode)
  zip / town / county   no usable point: the centre of the site's ZIP code, else of its town, else of its county
Only "site" and "address" points are exact enough to send someone to; the others are good for distance only.

    python scripts/enrich_sites.py TAGGED.csv FULL_211.csv OUT.csv [--geocode]
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foodpath.core.geo import STATE, Gazetteer, miles  # noqa: E402

CHECK_MILES = 15.0
EXACT = ("site", "address")


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


_NOT_A_PLACE = re.compile(r"https?://|www\.|\.(org|com|gov|net)\b|confidential|^p\.?\s*o\.?\s*box\b", re.I)


def street(r: dict) -> str:
    """The street address, or "" for what is not a place to go: a web link, a PO box, "Confidential" (shelters)."""
    parts = [" ".join(r.get(k, "").split()) for k in ("address_1", "address_2")]
    return ", ".join(p for p in parts if p and not _NOT_A_PLACE.search(p))


def plausible(gaz: Gazetteer, point: tuple[float, float], zipcode: str) -> bool:
    if point == (0.0, 0.0):
        return False
    if zipcode in gaz.zips:
        return miles(point, gaz.zips[zipcode][:2]) <= CHECK_MILES
    return gaz.in_state(point)


def fallback(gaz: Gazetteer, zipcode: str, city: str, counties: list[str]) -> tuple[tuple[float, float] | None, str]:
    if zipcode in gaz.zips:
        return gaz.zips[zipcode][:2], "zip"
    if city.upper() in gaz.places:
        return gaz.places[city.upper()], "town"
    for c in counties:
        if c.upper() in gaz.counties:
            return gaz.counties[c.upper()], "county"
    return None, ""


async def geocode_all(todo: list[tuple[str, str, str]]) -> dict[str, tuple[float, float]]:
    """Census only (no OpenStreetMap: a bulk job must not hit its free service); kept when it lands in the same ZIP area."""
    from foodpath.adapters.geocode import Geocoder
    geo = Geocoder(services=("census",))
    out = {}
    for rid, addr, zipcode in todo:
        o = await geo.resolve(addr)
        if o is not None and o.precision == "address" and plausible(geo.gaz, o.point, zipcode):
            out[rid] = o.point
    return out


def write(path: str, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("tagged")
    p.add_argument("full")
    p.add_argument("out")
    p.add_argument("--geocode", action="store_true", help="geocode street addresses 211 has no usable point for (Census)")
    p.add_argument("--names-only", action="store_true", help="only add agency_name and site_name to an already enriched file")
    a = p.parse_args(argv)
    gaz = Gazetteer.default()
    full = {f"in211-{r['agency_id']}-{r['site_id']}-{slug(r['service_name'])}": r
            for r in csv.DictReader(open(a.full, encoding="utf-8-sig"))}
    rows = list(csv.DictReader(open(a.tagged, encoding="utf-8-sig")))
    for row in rows:                                     # who runs it and the place's own name (the tagged file has
        r = full.get(row["resource_id"]) or {}           # only the service name: "Food Pantry")
        row["agency_name"], row["site_name"] = " ".join(r.get("agency_name", "").split()), " ".join(r.get("site_name", "").split())
    if a.names_only:
        write(a.out, rows)
        print(f"{a.out}: {len(rows)} sites | named {sum(bool(r['site_name']) for r in rows)}")
        return 0
    todo, stats = [], collections.Counter()
    for row in rows:
        r = full.get(row["resource_id"])
        row["address"], row["phone"] = (street(r), " ".join(r.get("site_number", "").split())) if r else ("", "")
        point = None
        if r and r.get("latitude") and r.get("longitude"):
            try:
                point = (round(float(r["latitude"]), 6), round(float(r["longitude"]), 6))
            except ValueError:
                point = None
        if point and plausible(gaz, point, row["zipcode"]):
            row["lat"], row["lon"], row["geo_precision"] = point[0], point[1], "site"
        else:
            row["lat"] = row["lon"] = row["geo_precision"] = ""
            if row["address"]:
                todo.append((row["resource_id"], f"{row['address']}, {row['city']}, {STATE} {row['zipcode']}".replace(", ,", ","), row["zipcode"]))
        stats["joined" if r else "not in full export"] += 1
    coded = asyncio.run(geocode_all(todo)) if a.geocode and todo else {}
    for row in rows:
        if row["geo_precision"]:
            continue
        if row["resource_id"] in coded:
            (row["lat"], row["lon"]), row["geo_precision"] = coded[row["resource_id"]], "address"
            continue
        point, how = fallback(gaz, row["zipcode"], row["city"], [c for c in re.split(r"[|;]", row.get("counties", "")) if c.strip()])
        if point:
            row["lat"], row["lon"], row["geo_precision"] = point[0], point[1], how
    stats.update(row["geo_precision"] or "no point" for row in rows)
    write(a.out, rows)
    print(f"{a.out}: {len(rows)} sites | " + ", ".join(f"{k} {v}" for k, v in sorted(stats.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
