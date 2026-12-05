"""Builds foodpath/data/geo-in.json.gz, the offline Indiana gazetteer behind the starting-point step (no model calls,
no network at run time): every Indiana ZIP code (Census ZCTA) with its centre point and main county, every town (Census
place) and every county, each with a centre point.

Sources (US Census Bureau, public domain): the 2023 Gazetteer files (ZCTA, places, counties) and the 2020 ZCTA-to-county
relationship file. ZIP codes with no ZCTA (post office boxes, single buildings) come from the GeoNames US postal codes
(CC BY 4.0), placed at their post office's town. Run:  python scripts/build_geo.py [download-dir]
Only refresh the post-office ZIP codes in the current file:  python scripts/build_geo.py --post-office [download-dir]"""
from __future__ import annotations

import csv
import gzip
import io
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

GAZ = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2023_Gazetteer/"
POSTAL = "https://download.geonames.org/export/zip/US.zip"
REL = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_county20_natl.txt"
STATE_FIPS, STATE = "18", "IN"
OUT = Path(__file__).resolve().parents[1] / "foodpath" / "data" / "geo-in.json.gz"


def fetch(url: str, cache: Path) -> str:
    path = cache / url.rsplit("/", 1)[1]
    if not path.exists():
        path.write_bytes(urllib.request.urlopen(url, timeout=120).read())
    raw = path.read_bytes()
    if path.suffix == ".zip":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            raw = z.read(max(z.infolist(), key=lambda i: i.file_size))     # the data, not a readme
    return raw.decode("utf-8-sig", errors="replace")


def rows(text: str, delim: str = "\t"):
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    for r in reader:
        yield {k.strip(): (v or "").strip() for k, v in r.items() if k}


def county_name(namelsad: str) -> str:
    return re.sub(r"\s+County$", "", namelsad).upper()


def main(cache: Path) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    counties = {}
    for r in rows(fetch(GAZ + "2023_Gaz_counties_national.zip", cache)):
        if r["USPS"] == STATE:
            counties[county_name(r["NAME"])] = [round(float(r["INTPTLAT"]), 5), round(float(r["INTPTLONG"]), 5)]
    # a ZCTA's county: the one holding most of its land
    best: dict[str, tuple[int, str]] = {}
    for r in rows(fetch(REL, cache), "|"):
        z, cty = r["GEOID_ZCTA5_20"], r["GEOID_COUNTY_20"]
        if z and cty.startswith(STATE_FIPS):
            land = int(r["AREALAND_PART"] or 0)
            if land >= best.get(z, (-1, ""))[0]:
                best[z] = (land, county_name(r["NAMELSAD_COUNTY_20"]))
    zips = {}
    for r in rows(fetch(GAZ + "2023_Gaz_zcta_national.zip", cache)):
        if r["GEOID"] in best:
            zips[r["GEOID"]] = [round(float(r["INTPTLAT"]), 5), round(float(r["INTPTLONG"]), 5), best[r["GEOID"]][1]]
    places = {}
    for r in rows(fetch(GAZ + "2023_Gaz_place_national.zip", cache)):
        if r["USPS"] == STATE:
            name = re.sub(r"\s+(city|town|CDP|village|(city|town) \(balance\))$", "", r["NAME"]).upper()
            places.setdefault(name, [round(float(r["INTPTLAT"]), 5), round(float(r["INTPTLONG"]), 5)])
    doc = {"state": STATE, "zips": zips, "places": places, "counties": counties}
    write(add_post_office_zips(doc, cache))


def add_post_office_zips(doc: dict, cache: Path) -> dict:
    """Real ZIP codes with no ZCTA: nobody lives in them, so they only answer a typed ZIP code, never "the nearest ZIP"."""
    po = {}
    for line in fetch(POSTAL, cache).splitlines():
        f = line.split("\t")
        if len(f) > 10 and f[4] == STATE and f[1] not in doc["zips"] and f[9] and f[10]:
            po[f[1]] = [round(float(f[9]), 5), round(float(f[10]), 5), f[5].upper(), f[2]]
    doc["po_zips"] = po
    doc["source"] = ("US Census Bureau 2023 Gazetteer + 2020 ZCTA-county relationship (public domain); "
                     "post-office ZIP codes: GeoNames US postal codes (CC BY 4.0)")
    return doc


def write(doc: dict) -> None:
    zips, places, counties = doc["zips"], doc["places"], doc["counties"]
    OUT.write_bytes(gzip.compress(json.dumps(doc, separators=(",", ":"), sort_keys=True).encode(), mtime=0))
    print(f"{OUT}: {len(zips)} ZIP codes (+{len(doc.get('po_zips', {}))} post office), {len(places)} towns, {len(counties)} counties, {OUT.stat().st_size} bytes")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--post-office"]
    cache = Path(args[0]) if args else Path(".geo-cache")
    if "--post-office" in sys.argv:
        cache.mkdir(parents=True, exist_ok=True)
        write(add_post_office_zips(json.loads(gzip.decompress(OUT.read_bytes())), cache))
    else:
        main(cache)
