"""The person's starting point: an exact place (phone location or a geocoded address) that the search is centred on and
directions start from. Resolved without any model call: phone coordinates and ZIP / town / county answers from the
offline Indiana gazetteer (foodpath/data/geo-in.json.gz, scripts/build_geo.py); street addresses through a geocoder
adapter (foodpath/adapters/geocode.py).

Sites carry their own coordinates (scripts/enrich_sites.py: the 211 record's point, checked against its ZIP code); a site
without them is placed at its ZIP code's centre (else its town's, else its county's). Distances are straight-line."""
from __future__ import annotations

import gzip
import json
import math
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from foodpath.core.models import Site

DATA = Path(__file__).resolve().parents[1] / "data" / "geo-in.json.gz"
STATE, STATE_NAME = "IN", "Indiana"
NEARBY_MILES = 30.0       # the search covers the starting point's county and every county whose centre is this close
IN_STATE_MILES = 15.0     # a point farther than this from every Indiana ZIP code centre is not in Indiana


def miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


@dataclass
class Origin:
    """Where the person starts. `map_query` is what a map link uses (coordinates for a phone location, the matched
    address otherwise); `counties` is the search area."""
    lat: float
    lon: float
    label: str
    precision: str             # gps | address | zip | town | county
    zipcode: str = ""
    county: str = ""
    map_query: str = ""
    counties: tuple[str, ...] = ()

    @property
    def point(self) -> tuple[float, float]:
        return (self.lat, self.lon)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["counties"] = list(self.counties)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Origin":
        return cls(**{**d, "counties": tuple(d.get("counties") or ())})


class Gazetteer:
    def __init__(self, doc: dict):
        self.zips: dict[str, tuple[float, float, str]] = {z: (v[0], v[1], v[2]) for z, v in doc["zips"].items()}
        self.places: dict[str, tuple[float, float]] = {p: (v[0], v[1]) for p, v in doc["places"].items()}
        self.counties: dict[str, tuple[float, float]] = {c: (v[0], v[1]) for c, v in doc["counties"].items()}
        # ZIP codes nobody lives in (post office boxes, single buildings): they answer a typed ZIP code, never "the nearest ZIP"
        self.po_zips: dict[str, tuple[float, float, str]] = {z: (v[0], v[1], v[2]) for z, v in doc.get("po_zips", {}).items()}

    @classmethod
    @lru_cache(maxsize=1)
    def default(cls) -> "Gazetteer":
        return cls(json.loads(gzip.decompress(DATA.read_bytes())))

    # ----- places -----
    def nearest_zip(self, point: tuple[float, float]) -> tuple[str, float]:
        z = min(self.zips, key=lambda k: miles(point, self.zips[k][:2]))
        return z, miles(point, self.zips[z][:2])

    def in_state(self, point: tuple[float, float]) -> bool:
        return self.nearest_zip(point)[1] <= IN_STATE_MILES

    def nearby_counties(self, point: tuple[float, float], home: str) -> tuple[str, ...]:
        near = {c for c, p in self.counties.items() if miles(point, p) <= NEARBY_MILES}
        return tuple(sorted(near | ({home} if home else set())))

    def site_point(self, site: Site) -> tuple[float, float] | None:
        if site.lat is not None and site.lon is not None:
            return (site.lat, site.lon)
        if site.zipcode in self.zips:
            return self.zips[site.zipcode][:2]
        if site.city.upper() in self.places:
            return self.places[site.city.upper()]
        for c in site.counties:
            if c.upper() in self.counties:
                return self.counties[c.upper()]
        return None

    # ----- origins -----
    def origin_at(self, point: tuple[float, float], label: str, precision: str, map_query: str = "") -> Origin:
        """An origin for a point already known to be in Indiana: its ZIP code, town and search area from the gazetteer."""
        z, _ = self.nearest_zip(point)
        county = self.zips[z][2]
        return Origin(lat=round(point[0], 6), lon=round(point[1], 6), label=label, precision=precision, zipcode=z, county=county,
                      map_query=map_query or f"{point[0]:.6f},{point[1]:.6f}", counties=self.nearby_counties(point, county))

    def from_phone(self, lat: float, lon: float) -> Origin | None:
        point = (lat, lon)
        if not self.in_state(point):
            return None
        o = self.origin_at(point, "", "gps")
        o.label = f"Your current location (ZIP {o.zipcode})"
        return o

    def is_zip(self, z: str) -> bool:
        return z in self.zips or z in self.po_zips

    def zip_origin(self, z: str) -> Origin:
        """The centre of a ZIP code (no town in the label: a ZIP code's nearest town centre is often the wrong town); a
        post-office ZIP code starts from its post office's town."""
        if z in self.zips:
            return self.origin_at(self.zips[z][:2], f"ZIP {z}, {STATE_NAME}", "zip", f"{z}, {STATE_NAME}")
        lat, lon, county = self.po_zips[z]
        o = self.origin_at((lat, lon), f"ZIP {z}, {STATE_NAME}", "zip", f"{z}, {STATE_NAME}")
        o.zipcode, o.county, o.counties = z, county, self.nearby_counties((lat, lon), county)
        return o

    def unknown_zip(self, text: str) -> str | None:
        """The ZIP code ending the text ("46656", "South Bend 46656"; not a 5-digit house number) when it is no Indiana ZIP code."""
        m = re.search(r"\b(\d{5})(?:-\d{4})?\s*$", text)
        return m.group(1) if m and not self.is_zip(m.group(1)) else None

    def from_text(self, text: str) -> Origin | None:
        """A ZIP code, a town or a county on its own ("46617", "South Bend", "South Bend, IN", "St. Joseph County")."""
        t = " ".join(text.replace(",", " ").split()).upper()
        t = re.sub(rf"\s+({STATE}|{STATE_NAME.upper()})(?=\s+\d{{5}}|$)", "", t).strip()
        t = re.sub(r"^SAINT\s+", "ST. ", t)
        m = re.fullmatch(r"(?:(.+?)\s+)?(\d{5})(?:-\d{4})?", t)
        if m and self.is_zip(m.group(2)) and (not m.group(1) or m.group(1) in self.places):
            return self.zip_origin(m.group(2))
        cty = re.fullmatch(r"(.+?)\s+COUNTY", t)
        name = cty.group(1) if cty else ""
        name = name.replace("ST ", "ST. ") if name.startswith("ST ") else name
        if name in self.counties:
            label = f"{name.title()} County, {STATE_NAME}"
            return self.origin_at(self.counties[name], label, "county", label)
        if t in self.places:
            label = f"{t.title()}, {STATE}"
            return self.origin_at(self.places[t], label, "town", label)
        return None

    def zip_in(self, text: str) -> str | None:
        return next((z for z in re.findall(r"\b(\d{5})\b", text) if self.is_zip(z)), None)
