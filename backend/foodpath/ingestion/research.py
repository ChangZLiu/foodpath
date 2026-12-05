"""Researched provider records (data/research/<area>/providers.json) -> Site rows, merged into a 211 sites file.

The research records carry what the 211 export lacks: the provider's own food hours (including "1st and 3rd Tuesday"
and one-off dates), who can come and what to bring in plain words, visit limits, ZIP-code limits and the foods handed
out, each checked against cited sources. This module maps them onto the search vocabulary (categories, intake methods,
documents, eligibility) and onto the extra Site fields, and replaces the 211 rows they were matched to.

    python -m foodpath.ingestion.research RESEARCH_DIR BASE.json.gz OUT_DIR --version V [--geocode]

RESEARCH_DIR holds providers.json, load_rules.json (records to leave out, and per-record corrections, each with a
reason) and work/in211_stjoseph_food.json (the 211 rows the research started from, to find the replaced site ids).
Coordinates: the street address geocoded by the US Census Bureau (--geocode; results cached in
RESEARCH_DIR/work/geocode_cache.json so rebuilds are offline), else the ZIP code centre (distance only).
Like convert.py, a record that fails validation is rejected and listed in the manifest, never silently fixed.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from foodpath.core.engine.vocab import DAY_VALUES, SERVICE_CATEGORY_DESCRIPTIONS
from foodpath.core.geo import Gazetteer
from foodpath.core.models import Site
from foodpath.ingestion.convert import MAX_REJECT_SHARE, encode

FOOD, BENEFITS = "Food Assistance", "Financial Assistance and Benefits"
CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
STATUSES = {"active": "active", "moved": "active", "unclear": "unclear"}     # "closed" is never loaded
INTAKE = {"walk_in": "walk_in", "drive_thru": "walk_in", "call_first": "call", "appointment": "appointment",
          "online_signup": "online"}
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
WEEKS = {"1st": 1, "2nd": 2, "3rd": 3, "4th": 4, "5th": 5, "last": -1}
DOCS = (  # (pattern on the provider's wording, document tag); wording that matches none stays in the rules text only
    (r"\bphoto\b|\bpicture id\b|\bid\b|driver'?s license", "photo_id"),
    (r"proof of (address|residency)|mail showing|current address|piece of mail|utility bill or lease", "proof_of_address"),
    (r"proof of income|income verification", "proof_of_income"),
    (r"birth certificate", "birth_certificate"),
    (r"social security|\bssns?\b", "social_security"),
)
# research provenance, not for people: "(per 211)", "(per 211; first visit only)" -> "(first visit only)"
_PROVENANCE = re.compile(r"\s*\((?:[^()]*\b(?:per|211|not stated|older county guide|foodpantries|aggregator|spreadsheet|fnb)\b[^()]*)\)", re.I)
# " per 211" inside a rule is research provenance; the rest of the wording is kept as researched (see README)
_PER_211 = re.compile(r"\s+per 211\b", re.I)
_OPEN = re.compile(r"^(open|anyone|all are welcome|free;)", re.I)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def _clean(s) -> str:
    s = " ".join(str(s or "").split())
    return _PROVENANCE.sub(lambda x: f" ({p})" if (p := _first_visit(x.group(0))) else "", s).strip(" ;,")


def _rule(s) -> str:
    """A rule as researched, minus provenance markers; "none" means no rule."""
    s = _PER_211.sub("", _clean(s)).strip(" ;,.")
    return "" if s.lower() in ("none", "n/a", "") else s


def _first_visit(paren: str) -> str:
    for part in re.split(r"[;,]", paren.strip(" ()")):
        if re.search(r"first visit|every visit|first appointment", part, re.I):
            return part.strip()
    return ""


_NOTE_PAREN = re.compile(r"211|listed|\bper\b|formerly|unconfirmed|\bno regular\b", re.I)


def _short(s: str, keep_place: bool = False) -> str:
    """A display name. Provider: no parentheses ("St. Vincent de Paul of North Central Indiana", not "... (formerly
    ...)"). Program (keep_place): keeps a short one that tells two sites apart ("(South Bend West)"), drops research
    notes ("(listed in 211 as Soup Kitchen)") and long descriptions."""
    def keep(m):
        inner = m.group(1)
        return m.group(0) if keep_place and len(inner) <= 30 and not _NOTE_PAREN.search(inner) else ""
    return " ".join(re.sub(r"\s*\(([^)]*)\)", keep, s or "").split()).strip(" -–")


def _minute(v) -> int | None:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(v or "").strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return 1440 if (h, mi) == (24, 0) else h * 60 + mi if h < 24 and mi < 60 else None


def _months(note: str) -> tuple[int, ...]:
    """'Jan-Oct' -> 1..10; 'November and December' -> (11, 12); no month named -> () = every month."""
    found = [(m.start(), MONTHS[m.group(1).lower()[:3]]) for m in
             re.finditer(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", note or "", re.I)]
    if len(found) == 2 and re.search(r"[-–]|\bthrough\b|\bto\b", (note or "")[found[0][0]:found[1][0] + 1]):
        a, b = found[0][1], found[1][1]
        return tuple(range(a, b + 1)) if a <= b else tuple(list(range(a, 13)) + list(range(1, b + 1)))
    return tuple(sorted({m for _, m in found}))


def schedule(rec: dict) -> tuple[tuple, tuple, tuple, list[str]]:
    """(weekly windows, monthly windows, dates, warnings). Entries without both times stay in hours_text only."""
    weekly, monthly, dates, warn = [], [], [], []
    for e in rec.get("schedule") or []:
        day, s, t = str(e.get("day") or "").lower()[:3], _minute(e.get("start")), _minute(e.get("end"))
        rec_ = str(e.get("recurrence") or "weekly").strip().lower()
        if day not in DAY_VALUES or s is None or t is None or not s < t:
            warn.append(f"schedule entry not loaded (needs a day, start and end): {e}")
            continue
        if m := re.match(r"one-time (\d{4}-\d{2}-\d{2})", rec_):
            dates.append((m.group(1), s, t))
        elif rec_ == "weekly":
            weekly.append((day, s, t))
        else:
            weeks = tuple(sorted({WEEKS[w.strip()] for w in rec_.split(",") if w.strip() in WEEKS}))
            if not weeks or any(w.strip() not in WEEKS for w in rec_.split(",")):
                warn.append(f"schedule entry not loaded (unknown recurrence {rec_!r}): {e}")
                continue
            monthly.append((day, s, t, weeks, _months(e.get("note") or "")))
    merged: dict[tuple, set[int]] = {}             # 2nd, 3rd and 4th Tuesday 2-5 pm -> one window, weeks (2, 3, 4)
    for day, s, t, weeks, months in monthly:
        merged.setdefault((day, s, t, months), set()).update(weeks)
    monthly = [(d, s, t, tuple(sorted(w)), m) for (d, s, t, m), w in merged.items()]
    return tuple(dict.fromkeys(weekly)), tuple(monthly), tuple(dict.fromkeys(dates)), warn


def documents(rec: dict) -> tuple[tuple[str, ...], list[str]]:
    tags, words = set(), []
    for d in rec.get("documents_required") or []:
        text = _clean(d)
        words.append(text)
        if re.search(r"\bif applicable\b|ebt|badge|fmnp|checks\b", text, re.I):
            continue                                    # a payment card or voucher, not a document to check
        tags |= {tag for pat, tag in DOCS if re.search(pat, text, re.I)}
    return tuple(sorted(tags)), words


def eligibility(rec: dict) -> tuple[str, ...]:
    e = rec.get("eligibility") or {}
    age, income = str(e.get("age") or ""), str(e.get("income") or "")
    tags = set()
    if re.search(r"\b60\b|senior|older adult", age, re.I):
        tags.add("senior")
    if re.search(r"pregnan|infant", age, re.I):
        tags |= {"pregnant", "family"}
    if re.search(r"18 and under|under 18|children", age, re.I) and "pregnant" not in tags:
        tags.add("youth")
    if income and not re.search(r"no financial", income, re.I):
        tags.add("low_income")
    return tuple(sorted(tags))


def rules(rec: dict, doc_words: list[str]) -> tuple[str, ...]:
    e = rec.get("eligibility") or {}
    out = []
    said_open = False
    for key in ("residency", "age", "income", "other"):
        v = _rule(e.get(key))
        if v and _OPEN.match(v):
            said_open = True
        elif v:
            out.append(v)
    if not out and said_open:
        out.append("Open to everyone")
    if "delivery" in (rec.get("intake") or []):
        out.append("Delivers food to your home")
    if doc_words:
        out.append("Bring: " + "; ".join(doc_words))
    return tuple(dict.fromkeys(out))


def categories(rec: dict) -> tuple[str, ...]:
    cats = [FOOD]
    if rec.get("service_type") == "grocery_benefit" and re.search(r"snap", rec.get("program_name") or "", re.I) \
            or re.search(r"township assistance", rec.get("program_name") or "", re.I):
        cats.append(BENEFITS)
    assert all(c in SERVICE_CATEGORY_DESCRIPTIONS for c in cats)
    return tuple(cats)


def to_site(rec: dict, site_id: str, point: dict | None, gaz: Gazetteer, source: str) -> tuple[Site, list[str]]:
    provider, program = _short(rec.get("provider_name")), _short(rec.get("program_name"), keep_place=True)
    if not provider or not program:
        raise ValueError("missing provider_name or program_name")
    status = STATUSES.get(str(rec.get("status") or "").lower())
    if status is None:
        raise ValueError(f"status {rec.get('status')!r} is not loaded")
    address, city = _clean(rec.get("address")), _clean(rec.get("city")) or "South Bend"
    if not address or not re.match(r"\d", address):
        raise ValueError("no street address to send someone to")
    zipcode = _clean(rec.get("zip")) or (point or {}).get("zip", "")
    if not re.fullmatch(r"\d{5}", zipcode):
        raise ValueError(f"bad or missing zip {zipcode!r}")
    weekly, monthly, dates, warn = schedule(rec)
    docs, doc_words = documents(rec)
    lat = lon = None
    precision = ""
    if point:
        lat, lon, precision = point["lat"], point["lon"], "address"
    elif zipcode in gaz.zips:
        lat, lon, precision = gaz.zips[zipcode][0], gaz.zips[zipcode][1], "zip"
    county = gaz.zips[zipcode][2] if zipcode in gaz.zips else "ST. JOSEPH"
    zips = tuple(z for z in (rec.get("eligibility") or {}).get("zip_codes") or [] if re.fullmatch(r"\d{5}", str(z)))
    name = program if provider.lower() in program.lower() else f"{provider} – {program}"
    site = Site(
        site_id=site_id, name=name, categories=categories(rec), counties=(county.upper().removesuffix(" COUNTY"),),
        city=city, zipcode=zipcode, windows=weekly,
        intake_methods=tuple(sorted({INTAKE[i] for i in rec.get("intake") or [] if i in INTAKE})),
        document_requirements=docs, eligibility=eligibility(rec), address=address, phone=_clean(rec.get("phone")),
        lat=lat, lon=lon, geo_precision=precision, source=source, updated_at=time.strftime("%Y-%m-%d"),
        provider=_clean(rec.get("provider_name")), program=_clean(rec.get("program_name")), monthly=monthly, dates=dates,
        hours_text=_clean(rec.get("schedule_text")), hours_note=_clean(rec.get("schedule_exceptions")),
        foods=tuple(_clean(f) for f in rec.get("foods_provided") or [] if _clean(f)), food_format=_clean(rec.get("food_format")),
        visit_limit=_clean(rec.get("visit_limit")), zip_limits=zips, rules=rules(rec, doc_words),
        website=_clean(rec.get("website")), status=status, confidence=_clean(rec.get("confidence")).lower(),
        sources=tuple(dict.fromkeys(s["url"] for s in rec.get("sources") or [] if str(s.get("url", "")).startswith("http"))),
        checked_at=max((str(s.get("accessed") or "") for s in rec.get("sources") or []), default=""),
    )
    return site, warn


def in211_ids(rec: dict, seed: list[dict]) -> list[str]:
    """The 211 resource ids a record replaces, from its 'Agency + Service' match text."""
    m = str(rec.get("in211_match") or "")
    if " + " not in m:
        return []
    agency, service = (x.strip() for x in m.split(" + ", 1))
    service = re.sub(r"\s*\(.*\)\s*$", "", service)
    return [f"in211-{r['agency_id']}-{r['site_id']}-{slug(r['service_name'])}" for r in seed
            if r["agency_name"].strip() == agency and r["service_name"].strip() == service]


def geocode(records: list[dict], cache_path: Path, online: bool) -> dict[str, dict]:
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    if online:
        import httpx
        with httpx.Client(timeout=15, headers={"User-Agent": "FoodPath/1.0 (food assistance finder)"}) as client:
            for rec in records:
                q = f"{_clean(rec.get('address'))}, {_clean(rec.get('city')) or 'South Bend'}, IN {_clean(rec.get('zip'))}".strip()
                if q in cache or not re.match(r"\d", _clean(rec.get("address"))):
                    continue
                try:
                    r = client.get(CENSUS, params={"address": q, "benchmark": "Public_AR_Current", "format": "json"})
                    r.raise_for_status()
                    hits = r.json()["result"]["addressMatches"]
                except Exception as e:                     # noqa: BLE001 - a failed lookup falls back to the ZIP centre
                    print(f"geocode failed for {q!r}: {e}", file=sys.stderr)
                    continue
                cache[q] = ({"lat": round(float(hits[0]["coordinates"]["y"]), 6), "lon": round(float(hits[0]["coordinates"]["x"]), 6),
                             "zip": hits[0].get("addressComponents", {}).get("zip", ""), "matched": hits[0]["matchedAddress"]}
                            if hits else None)
                time.sleep(0.2)
        cache_path.write_text(json.dumps(cache, indent=1, sort_keys=True))
    return {q: v for q, v in cache.items() if v}


def build(research_dir: Path, base: dict, version: str, online_geocode: bool = False) -> tuple[dict, dict]:
    recs = json.loads((research_dir / "providers.json").read_text())
    load_rules = json.loads((research_dir / "load_rules.json").read_text())
    seed = json.loads((research_dir / "work" / "in211_stjoseph_food.json").read_text())
    exclude, patch = load_rules.get("exclude", {}), load_rules.get("patch", {})
    for rec in recs:
        rec.update({k: v for k, v in (patch.get(rec["id"]) or {}).items() if k != "reason"})
    points = geocode([r for r in recs if r["id"] not in exclude], research_dir / "work" / "geocode_cache.json", online_geocode)
    gaz = Gazetteer.default()

    matched = {r["id"]: in211_ids(r, seed) for r in recs}
    replaced = {i for ids in matched.values() for i in ids}
    uses = {}
    for ids in matched.values():
        for i in ids:
            uses[i] = uses.get(i, 0) + 1
    base_ids = {s["site_id"] for s in base["sites"]}
    source = f"Researched from provider and Food Bank sources ({research_dir.name}); see sources"
    sites, rejects, warnings, excluded, seen = [], [], [], [], set()
    for rec in recs:
        if rec["id"] in exclude:
            excluded.append({"id": rec["id"], "reason": exclude[rec["id"]]})
            continue
        ids = matched[rec["id"]]
        # one research record for one 211 row keeps the 211 id, so saved plans and history still resolve
        sid = ids[0] if len(ids) == 1 and uses[ids[0]] == 1 and ids[0] in base_ids else rec["id"]
        q = f"{_clean(rec.get('address'))}, {_clean(rec.get('city')) or 'South Bend'}, IN {_clean(rec.get('zip'))}".strip()
        try:
            if sid in seen:
                raise ValueError("duplicate site id")
            site, warn = to_site(rec, sid, points.get(q), gaz, source)
        except ValueError as e:
            rejects.append({"id": rec["id"], "error": str(e)[:200]})
            continue
        seen.add(sid)
        sites.append(site)
        warnings += [{"id": sid, "warning": w} for w in warn]

    kept = [s for s in base["sites"] if s["site_id"] not in replaced and s["site_id"] not in seen]
    total = len(sites) + len(rejects)
    doc = {"version": version, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "source": f"{base.get('source') or base.get('version')} + {research_dir.name} research",
           "sites": kept + [s.to_dict() for s in sites]}
    manifest = {
        "version": version, "base_version": base.get("version"), "research": str(research_dir.name),
        "base_sites": len(base["sites"]), "replaced_211_rows": sorted(replaced & base_ids),
        "researched_rows": total, "loaded": len(sites), "rejected": len(rejects), "rejects": rejects,
        "excluded": excluded, "warnings": warnings, "sites": len(doc["sites"]),
        "geo_precision": {p: sum(1 for s in sites if s.geo_precision == p) for p in sorted({s.geo_precision for s in sites})},
        "unclear_status": [s.site_id for s in sites if s.status == "unclear"],
        "ok": bool(sites) and (len(rejects) / total if total else 1.0) <= MAX_REJECT_SHARE,
    }
    return doc, manifest


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("research_dir")
    p.add_argument("base")
    p.add_argument("out_dir")
    p.add_argument("--version", required=True)
    p.add_argument("--geocode", action="store_true", help="look up new street addresses with the US Census geocoder")
    a = p.parse_args(argv)
    from foodpath.adapters.sites_memory import MemorySites
    import gzip
    raw = Path(a.base).read_bytes()
    base = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
    MemorySites.parse(raw)                                # the base must load as it is
    doc, manifest = build(Path(a.research_dir), base, a.version, a.geocode)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{a.version}.manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    if not manifest["ok"]:
        print(f"validation failed: {manifest['rejected']}/{manifest['researched_rows']} researched rows rejected", file=sys.stderr)
        return 1
    blob = encode(doc)
    MemorySites.parse(blob)                               # and so must the result
    (out / f"{a.version}.json.gz").write_bytes(blob)
    print(f"{manifest['sites']} sites written: {manifest['loaded']} researched ({len(manifest['replaced_211_rows'])} 211 rows "
          f"replaced, {manifest['rejected']} rejected, {len(manifest['excluded'])} left out)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
