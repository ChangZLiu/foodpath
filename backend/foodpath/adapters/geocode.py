"""Turns a typed starting point into an exact Indiana place (core/geo.Origin), without any model call.

Order: the offline gazetteer for a plain ZIP code, town or county; then street addresses through the US Census Bureau
geocoder (free, no key; needs a house number); then OpenStreetMap Nominatim (streets without a number, landmarks;
usage policy: at most one request a second, identified by User-Agent), restricted to Indiana; last, a ZIP code inside
an address that could not be matched. Every result must lie in Indiana. GEOCODERS (default "census,nominatim") picks
the online services, "" for offline only. Typed text is sent to those services; phone coordinates never are."""
from __future__ import annotations

import asyncio
import re
import time

import httpx

from foodpath.core.geo import STATE, STATE_NAME, Gazetteer, Origin

CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
INDIANA_BOX = "-88.10,42.77,-84.78,37.77"      # lon/lat viewbox: west, north, east, south


def _pretty(matched: str) -> str:
    """'227 W JEFFERSON BLVD, SOUTH BEND, IN, 46601' -> '227 W Jefferson Blvd, South Bend, IN 46601'."""
    parts = [p.strip() for p in matched.split(",")]
    if len(parts) >= 4 and parts[-2] == STATE:
        return f"{parts[0].title()}, {parts[1].title()}, {STATE} {parts[-1]}"
    return matched


class Geocoder:
    def __init__(self, gazetteer: Gazetteer | None = None, services: tuple[str, ...] = ("census", "nominatim"),
                 timeout_s: float = 6.0, client: httpx.AsyncClient | None = None):
        self.gaz = gazetteer or Gazetteer.default()
        self.services = services
        self._client = client or httpx.AsyncClient(timeout=timeout_s, headers={"User-Agent": "FoodPath/1.0 (food assistance finder)"})
        self._lock = asyncio.Lock()           # Nominatim: one request a second from this instance
        self._last_osm = 0.0

    @classmethod
    def from_env(cls, env) -> "Geocoder":
        services = tuple(s.strip() for s in env.get("GEOCODERS", "census,nominatim").split(",") if s.strip())
        return cls(services=services, timeout_s=float(env.get("GEOCODER_TIMEOUT_S", "6")))

    def from_phone(self, lat: float, lon: float) -> Origin | None:
        return self.gaz.from_phone(lat, lon)

    async def resolve(self, text: str) -> Origin | None:
        text = " ".join(text.split())[:200]
        local = self.gaz.from_text(text)
        if local is not None:
            return local
        for name in self.services:
            try:
                found = await (self._census(text) if name == "census" else self._nominatim(text) if name == "nominatim" else None)
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                found = None
            if found is not None:
                return found
        z = self.gaz.zip_in(text)
        if z:      # the street was not found but the ZIP code is real: start from its centre
            return self.gaz.zip_origin(z)
        return None

    def _accept(self, lat: float, lon: float, label: str) -> Origin | None:
        point = (lat, lon)
        if not self.gaz.in_state(point):
            return None
        return self.gaz.origin_at(point, label, "address", label)

    async def _census(self, text: str) -> Origin | None:
        if not re.match(r"\s*\d", text):        # it matches street addresses with a house number only
            return None
        q = text if re.search(rf"\b({STATE}|{STATE_NAME})\b", text, re.I) else f"{text}, {STATE}"
        r = await self._client.get(CENSUS, params={"address": q, "benchmark": "Public_AR_Current", "format": "json"})
        r.raise_for_status()
        for m in r.json()["result"]["addressMatches"]:
            if m.get("addressComponents", {}).get("state", STATE) == STATE:
                c = m["coordinates"]
                return self._accept(float(c["y"]), float(c["x"]), _pretty(m["matchedAddress"]))
        return None

    async def _nominatim(self, text: str) -> Origin | None:
        async with self._lock:
            wait = 1.0 - (time.monotonic() - self._last_osm)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                r = await self._client.get(NOMINATIM, params={"q": text, "format": "jsonv2", "addressdetails": 1, "limit": 3,
                                                              "countrycodes": "us", "viewbox": INDIANA_BOX, "bounded": 1})
            finally:
                self._last_osm = time.monotonic()
        r.raise_for_status()
        for hit in r.json():
            a = hit.get("address", {})
            if a.get("state") != STATE_NAME:
                continue
            street = " ".join(x for x in (a.get("house_number"), a.get("road")) if x)
            town = a.get("city") or a.get("town") or a.get("village") or a.get("hamlet") or ""
            name = hit.get("name") if hit.get("name") and hit.get("name") not in (a.get("road"), town) else ""
            label = ", ".join(x for x in (name, street, town) if x) + f", {STATE}" + (f" {a['postcode']}" if a.get("postcode") else "")
            return self._accept(float(hit["lat"]), float(hit["lon"]), label)
        return None
