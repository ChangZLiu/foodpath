"""OpenStreetMap food banks and pantries in one state (Overpass API) -> RawRecords, for cross-checking 211 and finding
places 211 does not list. OSM data is ODbL: credit "© OpenStreetMap contributors" wherever it is shown.

One query per state; the response is cached under the state's research folder (raw/osm.json) so later runs are
offline. Tags read: amenity=food_bank, social_facility=food_bank, social_facility:for~food."""
from __future__ import annotations

import json
import time
from pathlib import Path

from ..records import RawRecord

OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter")
QUERY = """[out:json][timeout:120];
area["ISO3166-2"="US-{code}"][admin_level=4]->.s;
(nwr["amenity"="food_bank"](area.s);nwr["social_facility"="food_bank"](area.s);nwr["social_facility:for"~"food"](area.s););
out center tags;"""


def fetch(code: str, cache: Path, refresh: bool = False) -> list[dict]:
    if cache.exists() and not refresh:
        return json.loads(cache.read_text())["elements"]
    import httpx
    last = None
    for attempt in range(4):                       # public servers are busy at times: retry, then try the other one
        url = OVERPASS[attempt % len(OVERPASS)]
        try:
            r = httpx.post(url, data={"data": QUERY.format(code=code.upper())}, timeout=180,
                           headers={"User-Agent": "FoodPath/1.0 (food assistance finder)"})
            r.raise_for_status()
            doc = r.json()
            break
        except Exception as e:                     # noqa: BLE001
            last = e
            time.sleep(5 * (attempt + 1))
    else:
        raise RuntimeError(f"OpenStreetMap (Overpass) did not answer: {last}")
    doc["fetched_at"] = time.strftime("%Y-%m-%d")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(doc))
    return doc["elements"]


def read(code: str, cache: Path, refresh: bool = False) -> tuple[list[RawRecord], dict]:
    elements = fetch(code, cache, refresh)
    recs = []
    for e in elements:
        t = e.get("tags") or {}
        name = t.get("name") or t.get("operator") or ""
        if not name:
            continue
        lat = e.get("lat", (e.get("center") or {}).get("lat"))
        lon = e.get("lon", (e.get("center") or {}).get("lon"))
        street = " ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street")) if x)
        recs.append(RawRecord(
            source="osm", source_id=f"{e['type']}/{e['id']}", agency=t.get("operator") or name, program=name,
            address=street, city=t.get("addr:city", ""), state=(t.get("addr:state") or code).upper()[:2],
            zipcode=(t.get("addr:postcode") or "")[:5], phone=t.get("phone") or t.get("contact:phone") or "",
            website=t.get("website") or t.get("contact:website") or "", hours_text=t.get("opening_hours", ""),
            lat=float(lat) if lat is not None else None, lon=float(lon) if lon is not None else None,
            extra={"osm_tags": {k: v for k, v in t.items() if k in ("amenity", "social_facility", "social_facility:for")}}))
    return recs, {"elements": len(elements), "records": len(recs)}
