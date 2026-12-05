"""Raw site export -> normalized sites file (design section 6.3). Shared by v1 (S3 file) and v2 (PostGIS loader).

Input: CSV with the HoosierHelp/211 tagged columns
    resource_id, service_name, service_categories, counties, city, zipcode, schedule_windows, intake_methods,
    document_requirements, eligibility        (+ optional address, phone, lat, lon, geo_precision, updated_at,
    agency_name, site_name; scripts/enrich_sites.py adds them from the full 211 export)
A place is titled by its 211 site name and service ("Brothers' Keepers – Food Pantry"); agency_name is its organization.
List columns are '|'-separated; schedule_windows is a JSON list of {"day", "start", "end"} or minute fields.

Output: {"version", "created_at", "source", "sites": [Site...]} as gzip JSON plus a manifest with counts and rejects.
Rows that fail validation are rejected (never silently fixed); the "current" pointer moves only when the rejected
share is below a threshold.

    python -m foodpath.ingestion.convert raw.csv out_dir --version v3 [--source "Indiana 211 snapshot"]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import re
import sys
import time
from pathlib import Path

from foodpath.core.engine.vocab import DAY_VALUES, DOCUMENTS, ELIGIBILITY, INTAKE_METHODS, SERVICE_CATEGORY_DESCRIPTIONS
from foodpath.core.models import Site

MAX_REJECT_SHARE = 0.05
GEO_PRECISIONS = ("", "site", "address", "zip", "town", "county")
_NONE_TAGS = {"none", "empty", "varies", ""}


def _split(v) -> list[str]:
    return [p.strip() for p in str(v or "").split("|") if p.strip()]


def _clean(v) -> str:
    return " ".join(str(v or "").split())


def _minute(item: dict, key: str) -> int | None:
    if f"{key}_minute" in item:
        try:
            return int(item[f"{key}_minute"])
        except (TypeError, ValueError):
            return None
    v = str(item.get(key, ""))
    if key == "end" and v == "24:00":
        return 1440
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", v.strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def parse_windows(raw) -> tuple[tuple[str, int, int], ...]:
    if not str(raw or "").strip():
        return ()
    items = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(items, list):
        raise ValueError("schedule_windows is not a list")
    out = []
    for it in items:
        day = str(it.get("day", "")).lower() if isinstance(it, dict) else ""
        start, end = (_minute(it, "start"), _minute(it, "end")) if isinstance(it, dict) else (None, None)
        if day not in DAY_VALUES or start is None or end is None or not 0 <= start < end <= 1440:
            raise ValueError(f"bad schedule window {it!r}")
        out.append((day, start, end))
    return tuple(dict.fromkeys(out))


def _vocab_list(values: list[str], allowed: tuple[str, ...], name: str) -> tuple[str, ...]:
    vals = [v.lower() for v in values if v.lower() not in _NONE_TAGS]
    bad = [v for v in vals if v not in allowed]
    if bad:
        raise ValueError(f"unknown {name} {bad}")
    return tuple(sorted(set(vals)))


def display_name(site_name: str, service_name: str) -> str:
    """A place's title: the 211 site's name with its service ("Brothers' Keepers – Food Pantry"), not the service alone
    ("Food Pantry" names 376 places); the site name alone when it already says the service."""
    site, service = _clean(site_name), _clean(service_name)
    if not site:
        return service
    if not service or service.lower() in site.lower():
        return site
    return f"{site} – {service}"


def convert_row(row: dict, source: str) -> Site:
    service = _clean(row.get("service_name") or row.get("name"))
    sid, name = _clean(row.get("resource_id")), display_name(row.get("site_name", ""), service)
    if not sid or not name:
        raise ValueError("missing resource_id or service_name")
    cats = _split(row.get("service_categories"))
    if not cats or any(c not in SERVICE_CATEGORY_DESCRIPTIONS for c in cats):
        raise ValueError(f"unknown service category {cats}")
    zipcode = _clean(row.get("zipcode"))
    if zipcode and not re.fullmatch(r"\d{5}", zipcode):
        raise ValueError(f"bad zipcode {zipcode!r}")
    lat = float(row["lat"]) if str(row.get("lat") or "").strip() else None
    lon = float(row["lon"]) if str(row.get("lon") or "").strip() else None
    if (lat is None) != (lon is None) or (lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180)):
        raise ValueError("bad coordinates")
    precision = _clean(row.get("geo_precision")).lower()
    if precision not in GEO_PRECISIONS or (precision and lat is None):
        raise ValueError(f"bad geo_precision {precision!r}")
    docs = [d for d in _split(row.get("document_requirements"))]
    return Site(site_id=sid, name=name, categories=tuple(cats),
                counties=tuple(sorted({c.upper().removesuffix(" COUNTY") for c in _split(row.get("counties") or row.get("service_area"))})),
                city=_clean(row.get("city")), zipcode=zipcode, windows=parse_windows(row.get("schedule_windows")),
                intake_methods=_vocab_list(_split(row.get("intake_methods")), INTAKE_METHODS, "intake method"),
                document_requirements=_vocab_list(docs, DOCUMENTS, "document"),
                eligibility=_vocab_list(_split(row.get("eligibility") or row.get("eligibility_tags")), ELIGIBILITY, "eligibility"),
                address=_clean(row.get("address")), phone=_clean(row.get("phone")), lat=lat, lon=lon, geo_precision=precision,
                source=source, updated_at=_clean(row.get("updated_at")),
                provider=_clean(row.get("agency_name")), program=service if _clean(row.get("site_name")) else "")


def convert(csv_text: str, version: str, source: str) -> tuple[dict, dict]:
    sites, rejects, seen = [], [], set()
    for i, row in enumerate(csv.DictReader(io.StringIO(csv_text)), start=2):
        try:
            site = convert_row(row, source)
            if site.site_id in seen:
                raise ValueError("duplicate resource_id")
            seen.add(site.site_id)
            sites.append(site)
        except (ValueError, json.JSONDecodeError) as e:
            rejects.append({"line": i, "resource_id": _clean(row.get("resource_id")), "error": str(e)[:200]})
    total = len(sites) + len(rejects)
    doc = {"version": version, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "source": source,
           "sites": [s.to_dict() for s in sites]}
    manifest = {"version": version, "rows": total, "accepted": len(sites), "rejected": len(rejects),
                "reject_share": round(len(rejects) / total, 4) if total else 1.0, "rejects": rejects[:500],
                "ok": bool(sites) and (len(rejects) / total if total else 1.0) <= MAX_REJECT_SHARE}
    return doc, manifest


def encode(doc: dict) -> bytes:
    return gzip.compress(json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode(), mtime=0)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("csv")
    p.add_argument("out_dir")
    p.add_argument("--version", required=True)
    p.add_argument("--source", default="")
    a = p.parse_args(argv)
    doc, manifest = convert(Path(a.csv).read_text(encoding="utf-8"), a.version, a.source)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{a.version}.manifest.json").write_text(json.dumps(manifest, indent=2))
    if not manifest["ok"]:
        print(f"validation failed: {manifest['rejected']}/{manifest['rows']} rows rejected; pointer not moved", file=sys.stderr)
        return 1
    (out / f"{a.version}.json.gz").write_bytes(encode(doc))
    (out / "current").write_text(f"{a.version}.json.gz")
    print(f"{manifest['accepted']} sites written ({manifest['rejected']} rejected)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
