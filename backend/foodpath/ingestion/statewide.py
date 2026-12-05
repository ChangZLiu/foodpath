"""Statewide pantry enrichment: fill in what the 211 data lacks for each food pantry, in two steps.

Step 1, inventory: every food pantry in the current sites file, with what we already have for the three things a
person needs before going (documents to bring, the food hours, the foods handed out) and what is missing. Hours count as
"have" only when a cited source checked them: 211 hours are often the agency's office hours, not the food hours (the
South Bend research found them wrong for most pantries), so 211-only hours are rechecked. The pantries that need
anything are split into batches by county for research.

Step 2, enrich: each batch is researched from the web (data/research/<state>/BRIEF.md; LLM agents, read-only,
every fact cited) into results/<batch>.json. When a pantry publishes no list of foods it hands out, the foods it asks
donors for stand in, marked foods_source="donations" so the app can say so.

Then merge: the findings are checked and laid over the same site records (same site ids, so saved plans still resolve;
211's address, phone and map point are kept). A finding without a source, or that does not parse, is rejected and
listed in the manifest; the 211 values stay. A pantry found closed (with a source) is left out. Corrections the
research found to other fields (an address, a phone) are listed in the manifest for a person to review, never applied.

    python -m foodpath.ingestion.statewide inventory BASE.json.gz data/research/indiana [--batch-size 8]
    python -m foodpath.ingestion.statewide status data/research/indiana
    python -m foodpath.ingestion.statewide merge data/research/indiana BASE.json.gz data --version V
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
from pathlib import Path

from foodpath.ingestion.convert import MAX_REJECT_SHARE, encode
from foodpath.ingestion.research import _clean, documents, schedule

FOOD = "Food Assistance"
NEEDS = ("documents", "hours", "foods")
# a pantry: groceries to take home. Not meals, benefits offices, baby supplies or locator listings.
PANTRY = re.compile(r"pantry|food (?:distribution|cabinet|bank|box|shelf|closet)|commodit|grocer|fresh start market", re.I)
NOT_PANTRY = re.compile(r"locator|meal|kitchen|lunch|dinner|breakfast|wic\b|snap\b|voucher|baby|diaper|clothing pantry$", re.I)
STATUSES = ("active", "unclear", "closed")
OLD_FOODS = "2022"          # food lists from sources older than this are flagged for review
FOODS_SOURCES = {"distributed": "distributed", "donation_wishlist": "donations"}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def is_pantry(site: dict) -> bool:
    if FOOD not in site.get("categories", ()):
        return False
    what = site.get("program") or site["name"]
    return bool(PANTRY.search(what)) and not NOT_PANTRY.search(what)


def _hm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def have(site: dict) -> dict[str, bool]:
    """What the record already has, per NEEDS."""
    checked = bool(site.get("status") and site.get("sources"))
    return {
        "documents": bool(site.get("document_requirements")) or (checked and any(r.startswith("Bring:") or "No documents" in r
                                                                                  for r in site.get("rules") or ())),
        "hours": checked and bool(site.get("hours_text")),       # researched hours always keep the source's wording
        "foods": bool(site.get("foods")),
    }


def item(site: dict) -> dict:
    """One pantry as the researcher sees it: who and where, what 211 says, and what to find."""
    got = have(site)
    return {
        "site_id": site["site_id"], "name": site["name"], "provider": site.get("provider") or "", "address": site.get("address", ""),
        "city": site.get("city", ""), "zip": site.get("zipcode", ""), "county": (site.get("counties") or [""])[0],
        "state": site.get("state") or "IN",
        "phone": site.get("phone", ""), "website": site.get("website", ""),
        "hours_on_file": [f"{d} {_hm(s)}-{_hm(e)}" for d, s, e in site.get("windows") or ()],
        "documents_on_file": list(site.get("document_requirements") or ()),
        "foods_on_file": list(site.get("foods") or ()),
        "needs": [n for n in NEEDS if not got[n]],
    }


def inventory(base: dict, batch_size: int = 8, every_food: bool = False) -> tuple[list[dict], list[list[dict]]]:
    """(every pantry with its needs, batches of those needing anything, grouped by county)."""
    # every_food: every food-assistance site (a state pipeline's input is already 211's food pantry search)
    keep = (lambda s: FOOD in s.get("categories", ())) if every_food else is_pantry
    items = sorted((item(s) for s in base["sites"] if keep(s)), key=lambda i: (i["county"], i["city"], i["name"]))
    todo, batches = [i for i in items if i["needs"]], []
    by_county: dict[str, list[dict]] = {}
    for i in todo:
        by_county.setdefault(i["county"], []).append(i)
    small: list[dict] = []                        # counties with few pantries share a batch (one county stays together)
    for county in sorted(by_county):
        rows = by_county[county]
        if len(rows) >= batch_size:
            batches += [rows[k:k + batch_size] for k in range(0, len(rows), batch_size)]
            continue
        if len(small) + len(rows) > batch_size:
            batches.append(small)
            small = []
        small += rows
    if small:
        batches.append(small)
    return items, sorted(batches, key=lambda b: (b[0]["county"], b[0]["city"], b[0]["name"]))


def batch_name(n: int, rows: list[dict]) -> str:
    return f"b{n:03d}-{re.sub(r'[^a-z0-9]+', '-', rows[0]['county'].lower()).strip('-') or 'unknown'}"


def write_inventory(base: dict, out: Path, batch_size: int, every_food: bool = False) -> dict:
    items, batches = inventory(base, batch_size, every_food)
    (out / "batches").mkdir(parents=True, exist_ok=True)
    (out / "results").mkdir(parents=True, exist_ok=True)
    for old in (out / "batches").glob("b*.json"):
        old.unlink()
    names = []
    for n, rows in enumerate(batches, 1):
        name = batch_name(n, rows)
        names.append(name)
        (out / "batches" / f"{name}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    summary = {
        "base_version": base.get("version"), "created_at": time.strftime("%Y-%m-%d"), "pantries": len(items),
        "have": {n: sum(1 for i in items if n not in i["needs"]) for n in NEEDS},
        "need": {n: sum(1 for i in items if n in i["needs"]) for n in NEEDS},
        "to_research": sum(len(b) for b in batches), "batches": names,
    }
    (out / "inventory.json").write_text(json.dumps({"summary": summary, "pantries": items}, indent=1, ensure_ascii=False))
    return summary


# ----- merge -----
def _source_ok(part: dict, urls: set[str]) -> bool:
    return str(part.get("source_url") or "") in urls


def _norm(t: str) -> str:
    return " ".join(re.sub(r"[\u2018\u2019]", "'", re.sub(r"[\u201c\u201d]", '"', re.sub(r"[\u2013\u2014]", "-", t or ""))).lower().split())


_SAVED: dict[Path, dict[str, Path]] = {}


def saved_pages(pages: Path) -> dict[str, Path]:
    """Every saved page by URL, across all pantries (one search can find a page another pantry cites)."""
    if pages not in _SAVED:
        found: dict[str, Path] = {}
        for index in sorted(pages.glob("*/index.json")):
            for e in json.loads(index.read_text())["pages"]:
                if e.get("file"):
                    found.setdefault(e["url"], index.parent / e["file"])
        _SAVED[pages] = found
    return _SAVED[pages]


GUIDE_CHARS = 15_000          # a page this long usually lists many pantries (a county or food bank guide)
NEAR = 1_500


def _marks(site: dict) -> list[str]:
    """What identifies this pantry in a guide: its street number and name, phone digits, distinctive name words."""
    marks = []
    if m := re.match(r"(\d+)\s+(?:[nsew]\.?\s+|north |south |east |west )?(\w+)", (site.get("address") or "").lower()):
        marks.append(f"{m.group(1)} ")
    digits = re.sub(r"\D", "", site.get("phone") or "")
    if len(digits) >= 7:
        marks.append(digits[-7:-4] + digits[-4:])
    words = [w for w in re.findall(r"[a-z]{5,}", (site.get("name") or "").lower())
             if w not in {"pantry", "church", "community", "center", "united", "methodist", "baptist", "township", "trustee",
                          "ministries", "ministry", "county", "assistance", "christian", "catholic", "salvation", "army"}]
    return marks + words[:3]


def check_quotes(f: dict, pages: Path, site: dict | None = None) -> tuple[dict, list[str], list[str]]:
    """For findings read from saved pages (pantry_pages.py): each part's quote must appear in the saved page it cites,
    else that part is dropped. In a long guide listing many pantries, a quote with nothing of this pantry (street
    number, phone, name word) near it is kept but flagged for review. (finding, problems, warnings)"""
    if f.get("read_from") != "pages" or not pages.exists():         # web research (BRIEF.md) cites live pages
        return f, [], []
    files = saved_pages(pages)
    out, problems, warnings = dict(f), [], []
    for part in ("hours", "documents", "foods"):
        v = f.get(part)
        if not v:
            continue
        path, quote = files.get(str(v.get("source_url") or "")), _norm(v.get("quote") or "")
        text = _norm(path.read_text()) if path else ""
        if path is None:
            problems.append(f"{part}: source_url is not a saved page")
        elif not quote or quote not in text:
            problems.append(f"{part}: quote not found in the saved page")
        else:
            if site and len(text) > GUIDE_CHARS:
                marks = [_norm(m) for m in _marks(site)]
                spots = [m.start() for m in re.finditer(re.escape(quote), text)]
                if marks and not any(mk in text[max(0, i - NEAR): i + len(quote) + NEAR] for i in spots for mk in marks):
                    warnings.append(f"{part}: quote is in a long guide with nothing of this pantry near it")
            continue
        out[part] = None
    return out, problems, warnings


def apply(site: dict, f: dict) -> tuple[dict | None, list[str], list[str]]:
    """(the site with the finding laid over it, or None when it is closed; fields applied; problems). A part of the
    finding that fails a check is not applied and is listed as a problem; the 211 value stays."""
    urls = {s["url"] for s in f.get("sources") or [] if str(s.get("url", "")).startswith("http")}
    status = str(f.get("status") or "").lower()
    if status not in STATUSES:
        return site, [], [f"status {status!r} is not one of {STATUSES}"]
    if not urls:
        return site, [], ["no sources"]
    if status == "closed":
        return None, ["closed"], []
    out, done, problems = dict(site), [], []

    h = f.get("hours")
    if h:
        weekly, monthly, dates, warn = schedule(h)
        text = _clean(h.get("schedule_text")) or "; ".join(
            f"{e.get('day')} {e.get('start')}-{e.get('end')}" + ("" if (e.get("recurrence") or "weekly") == "weekly" else f" ({e['recurrence']})")
            for e in h.get("schedule") or [])
        if not _source_ok(h, urls):
            problems.append("hours: source_url is not in sources")
        elif not (weekly or monthly or dates or text):
            problems.append("hours: nothing to load")
        else:
            out.update(windows=[list(w) for w in weekly], monthly=[[w[0], w[1], w[2], list(w[3]), list(w[4])] for w in monthly],
                       dates=[list(w) for w in dates], hours_text=text, hours_note=_clean(h.get("schedule_exceptions")))
            done.append("hours")
            problems += [f"hours: {w}" for w in warn]

    d = f.get("documents")
    if d:
        words = [w for w in d.get("required") or [] if _clean(w)]
        if not _source_ok(d, urls):
            problems.append("documents: source_url is not in sources")
        elif words:
            tags, doc_words = documents({"documents_required": words})
            out["document_requirements"] = list(tags)
            out["rules"] = [r for r in out.get("rules") or [] if not r.startswith("Bring:")] + ["Bring: " + "; ".join(doc_words)]
            done.append("documents")
        elif d.get("none_required") is True:
            out["document_requirements"] = []
            out["rules"] = [r for r in out.get("rules") or [] if not r.startswith("Bring:")] + ["No documents needed"]
            done.append("documents")
        else:
            problems.append("documents: neither a list nor none_required")

    fd = f.get("foods")
    if fd:
        items = list(dict.fromkeys(_clean(x) for x in fd.get("items") or [] if _clean(x)))
        kind = FOODS_SOURCES.get(str(fd.get("source") or ""))
        if not _source_ok(fd, urls):
            problems.append("foods: source_url is not in sources")
        elif kind is None:
            problems.append(f"foods: source {fd.get('source')!r} is not one of {sorted(FOODS_SOURCES)}")
        elif not items:
            problems.append("foods: no items")
        else:
            out.update(foods=items[:40], foods_source=kind)
            done.append("foods")

    if f.get("visit_limit"):
        out["visit_limit"] = _clean(f["visit_limit"])
    if str(f.get("website") or "").startswith("http"):
        out["website"] = f["website"].strip()
    if done:
        out.update(status=status, confidence=str(f.get("confidence") or "").lower(),
                   sources=list(dict.fromkeys([*(site.get("sources") or []), *sorted(urls)])),
                   checked_at=max((str(s.get("accessed") or "") for s in f.get("sources") or []), default=""),
                   updated_at=time.strftime("%Y-%m-%d"))
    return out, done, problems


def merge(research: Path, base: dict, version: str) -> tuple[dict, dict]:
    findings: dict[str, dict] = {}
    unknown = []
    ids = {s["site_id"] for s in base["sites"]}
    for path in sorted((research / "results").glob("*.json")):
        for f in json.loads(path.read_text()):
            (findings.__setitem__(f["site_id"], f) if f.get("site_id") in ids else unknown.append(f.get("site_id")))
    sites, closed, rejects, applied = [], [], [], {n: 0 for n in NEEDS}
    to_check: list[dict] = []
    not_found = sorted(sid for sid, f in findings.items() if not f.get("sources"))     # nothing found (or not searched): kept as is
    corrections = [{"site_id": sid, **c} for sid, f in findings.items() for c in f.get("corrections") or [] if isinstance(c, dict)]
    for s in base["sites"]:
        f = findings.get(s["site_id"])
        if f is None or not f.get("sources"):
            sites.append(s)
            continue
        f, quote_problems, quote_warnings = check_quotes(f, research / "pages", s)
        new, done, problems = apply(s, f)
        problems = quote_problems + problems
        if quote_warnings:
            to_check.append({"site_id": s["site_id"], "warnings": quote_warnings})
        if problems:
            rejects.append({"site_id": s["site_id"], "problems": problems})
        if new is None:
            closed.append({"site_id": s["site_id"], "sources": [x.get("url") for x in f.get("sources") or []]})
            continue
        for n in done:
            applied[n] = applied.get(n, 0) + 1
        fd = f.get("foods") or {}
        dated = {x.get("url"): str(x.get("source_date") or "") for x in f.get("sources") or []}
        when = dated.get(fd.get("source_url"), "")
        if "foods" in done and re.match(r"(19|20)\d\d", when) and when[:4] < OLD_FOODS:
            to_check.append({"site_id": s["site_id"], "warnings": [f"foods: from a source dated {when}; may be out of date"]})
        h = f.get("hours") or {}
        said = " ".join(str(h.get(k) or "") for k in ("schedule_text", "quote"))
        if "hours" in done and re.search(r"\boffice\b|call (?:the )?(?:church|office)", said, re.I) and \
                (new.get("windows") or new.get("monthly")):
            to_check.append({"site_id": s["site_id"], "warnings": ["hours: the source mentions office hours; check these are food hours"]})
        sites.append(new)
    doc = {"version": version, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "source": f"{base.get('source') or base.get('version')} + {research.name} statewide enrichment", "sites": sites}
    failed = sum(1 for r in rejects if not all(p.startswith(("hours:", "documents:", "foods:")) for p in r["problems"]))
    manifest = {
        "version": version, "base_version": base.get("version"), "research": research.name, "findings": len(findings), "nothing_found": not_found,
        "applied": applied, "closed_left_out": closed, "corrections_to_review": corrections, "quotes_to_check": to_check, "unknown_site_ids": unknown, "rejects": rejects,
        "sites": len(sites), "ok": bool(findings) and failed / max(len(findings), 1) <= MAX_REJECT_SHARE and not unknown,
    }
    return doc, manifest


def status(research: Path) -> dict:
    batches = sorted(p.stem for p in (research / "batches").glob("b*.json"))
    done = {p.stem for p in (research / "results").glob("*.json")}
    retry = [f["site_id"] for p in sorted((research / "results").glob("*.json")) for f in json.loads(p.read_text())
             if not f.get("sources")]
    return {"batches": len(batches), "done": len(done & set(batches)), "todo": [b for b in batches if b not in done],
            "nothing_found": retry}


def _load(path: str) -> dict:
    raw = Path(path).read_bytes()
    return json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("inventory")
    a.add_argument("base")
    a.add_argument("research_dir")
    a.add_argument("--batch-size", type=int, default=8)
    s = sub.add_parser("status")
    s.add_argument("research_dir")
    m = sub.add_parser("merge")
    m.add_argument("research_dir")
    m.add_argument("base")
    m.add_argument("out_dir")
    m.add_argument("--version", required=True)
    args = p.parse_args(argv)
    research = Path(args.research_dir)
    if args.cmd == "inventory":
        print(json.dumps(write_inventory(_load(args.base), research, args.batch_size), indent=1)[:2000])
        return 0
    if args.cmd == "status":
        print(json.dumps(status(research), indent=1))
        return 0
    from foodpath.adapters.sites_memory import MemorySites
    doc, manifest = merge(research, _load(args.base), args.version)
    out = Path(args.out_dir)
    (out / f"{args.version}.manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    if not manifest["ok"]:
        print("validation failed; see the manifest", file=sys.stderr)
        return 1
    blob = encode(doc)
    MemorySites.parse(blob)                               # the result must load
    (out / f"{args.version}.json.gz").write_bytes(blob)
    print(f"{manifest['sites']} sites written; applied {manifest['applied']}; {len(manifest['closed_left_out'])} closed left "
          f"out; {len(manifest['rejects'])} with problems")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
