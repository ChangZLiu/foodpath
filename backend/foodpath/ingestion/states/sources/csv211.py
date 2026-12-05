"""A state's 211 food listings as a CSV -> RawRecords. The pipeline's main input (any state).

Columns are matched by name, case and spacing ignored; the first column whose name is in a field's list is used:

    field       accepted column names (examples from 211 exports, Open Referral HSDS and the HoosierHelp file)
    agency      agency, agency name, organization, organization name, provider, agency_name
    site        site, site name, location, location name, site_name
    program     program, service, service name, program name, service_name, name
    address     address, street, street address, address 1, address_1, address line 1
    city        city, locality
    state       state, state province, region
    zip         zip, zip code, zipcode, postal code, postal_code
    phone       phone, phone number, main phone, telephone
    email       email, e-mail
    website     website, url, web site, web
    hours       hours, hours of operation, schedule, schedule text, regular_schedule
    lat / lon   lat, latitude / lon, lng, longitude
    id          id, resource_id, service id, record id      (else one is made from agency, site, program and ZIP)

Only agency or program, and an address or city, are required. `address` may hold the whole line
("605 Road 36, Pasco, WA 99301"): city, state and ZIP are then read from it. Hours are 211's short form
("M-F, 9am-5pm.", "1st & 3rd Th, 1-2:30pm.") or free text, kept as written either way. Unused columns are listed in
the pull report."""
from __future__ import annotations

import csv
import re
from pathlib import Path

from ..records import RawRecord

ALIASES: dict[str, tuple[str, ...]] = {
    "agency": ("agency", "agency name", "organization", "organization name", "provider", "agency_name", "org name"),
    "site": ("site", "site name", "location", "location name", "site_name"),
    "program": ("program", "service", "service name", "program name", "service_name", "name"),
    "address": ("address", "street", "street address", "address 1", "address_1", "address line 1", "address1"),
    "address2": ("address 2", "address_2", "address line 2", "address2"),
    "city": ("city", "locality"),
    "state": ("state", "state province", "state_province", "region"),
    "zip": ("zip", "zip code", "zipcode", "postal code", "postal_code"),
    "phone": ("phone", "phone number", "main phone", "telephone", "phone_number"),
    "email": ("email", "e-mail", "email address"),
    "website": ("website", "url", "web site", "web"),
    "hours": ("hours", "hours of operation", "schedule", "schedule text", "regular_schedule", "hours_text"),
    "county": ("county", "county name"),
    "lat": ("lat", "latitude"),
    "lon": ("lon", "lng", "long", "longitude"),
    "id": ("id", "resource_id", "service id", "record id", "service_id"),
}
COLUMNS = ["id", "agency", "site", "program", "address", "city", "state", "zip", "county", "phone", "email", "website",
           "hours", "lat", "lon"]                                   # the standard header (what converters write)
_LINE = re.compile(r"^(?P<street>.*?),\s*(?P<city>[^,]+),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})(?:-\d{4})?\s*$")


def _norm(h: str) -> str:
    return " ".join(re.sub(r"[_\-]+", " ", (h or "").strip().lower()).split())


def _columns(header: list[str]) -> tuple[dict[str, str], list[str]]:
    by_norm = {_norm(h): h for h in header}
    used, out = set(), {}
    for field, names in ALIASES.items():
        for n in names:
            h = by_norm.get(_norm(n))
            if h is not None and h not in used:
                out[field], _ = h, used.add(h)
                break
    return out, [h for h in header if h not in used]


def _slug(s: str) -> str:
    """A readable id; long ones end in a short hash of the whole text, so two long names never collide."""
    import hashlib
    full = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return full if len(full) <= 60 else f"{full[:50].rstrip('-')}-{hashlib.sha1(full.encode()).hexdigest()[:8]}"


def _float(v: str) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f != 0 else None


def read(path: str | Path, state: str, source: str = "211") -> tuple[list[RawRecord], dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
        header = list(rows[0].keys()) if rows else []
    cols, unused = _columns(header)
    if not ({"agency", "program"} & set(cols)) or not ({"address", "city"} & set(cols)):
        raise ValueError(f"{path}: needs an agency or program column and an address or city column; found {header}")
    get = lambda row, k: " ".join(str(row.get(cols[k]) or "").split()) if k in cols else ""   # noqa: E731
    recs, rejected, seen = [], [], set()
    for n, row in enumerate(rows, 2):
        street, city, st, zipcode = get(row, "address"), get(row, "city"), get(row, "state").upper()[:2], get(row, "zip")[:5]
        m = _LINE.match(street)
        if m and not city:                         # the whole address in one column
            street, city, st, zipcode = m.group("street"), m.group("city"), st or m.group("state"), zipcode or m.group("zip")
        if get(row, "address2"):
            street = f"{street}, {get(row, 'address2')}"
        r = RawRecord(source=source, source_id=get(row, "id"), agency=get(row, "agency"), site=get(row, "site"),
                      program=get(row, "program"), address=street.strip(" ,"), city=city, state=st or state.upper(),
                      zipcode=zipcode, phone=get(row, "phone"), email=get(row, "email"), website=get(row, "website"),
                      hours_text=get(row, "hours"), lat=_float(get(row, "lat")), lon=_float(get(row, "lon")),
                      extra={"county": get(row, "county")} if get(row, "county") else {})
        if not (r.agency or r.program) or not (r.address or r.city):
            rejected.append({"row": n, "why": "needs a name and an address or city"})
            continue
        r.source_id = r.source_id or _slug("|".join([r.agency, r.site, r.program, r.zipcode or r.city]))
        if r.source_id in seen:
            continue
        seen.add(r.source_id)
        recs.append(r)
    return recs, {"file": str(path), "rows": len(rows), "records": len(recs), "rejected": rejected,
                  "columns_used": cols, "columns_unused": unused}


def write(records: list[RawRecord], path: str | Path) -> None:
    """The standard 211 CSV (COLUMNS), e.g. from a converter such as wa211_pdf."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for r in records:
            w.writerow([r.source_id, r.agency, r.site, r.program, r.address, r.city, r.state, r.zipcode,
                        r.extra.get("county", ""), r.phone, r.email, r.website, r.hours_text,
                        "" if r.lat is None else r.lat, "" if r.lon is None else r.lon])


def from_sites(sites: list[dict], state: str) -> list[RawRecord]:
    """A sites file's food places as standard records (to cross-check a state's existing data against new sources)."""
    out = []
    for s in sites:
        if "Food Assistance" not in (s.get("categories") or ()):
            continue
        out.append(RawRecord(source="211", source_id=s["site_id"], agency=s.get("provider") or s["name"].split(" – ")[0],
                             program=s.get("program") or s["name"], address=s.get("address", ""), city=s.get("city", ""),
                             state=state, zipcode=s.get("zipcode", ""), phone=s.get("phone", ""), website=s.get("website", ""),
                             hours_text=s.get("hours_text", ""), lat=s.get("lat"), lon=s.get("lon"),
                             extra={"county": (s.get("counties") or [""])[0]} if s.get("counties") else {}))
    return out
