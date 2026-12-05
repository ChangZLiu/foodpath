"""Washington 211 search printouts (search.wa211.org, "Print" -> PDF) -> RawRecords.

Each record in the printout reads:
    offered by <agency> at <site>      (or "offered at <agency>"; may wrap onto the next line)
    <service name>                     ("Food Pantry")
    Phone ... / Hours ... / Email ... / Website ... / Address <street>, <city>, WA <zip>   (each may wrap)
Page headers ("Food Pantries <date> search.wa211.org") and the disclaimer footer are dropped. The same search
platform serves other states' 211s, so this adapter is the one to reuse (or copy) for printouts from them."""
from __future__ import annotations

import re
from pathlib import Path

from ..records import RawRecord

FIELDS = ("Phone", "Hours", "Email", "Website", "Address", "Fax", "Text")
_FIELD = re.compile(rf"^({'|'.join(FIELDS)})\b\s*(.*)$")
_FOOTER = re.compile(r"\w+ 211 provides this information.*?affiliation with \w+ 211\.\s*\d+\s*/\s*\d+", re.S)
_HEADER = re.compile(r"^[^\n]*\d{1,2}/\d{1,2}/\d{4}\s*\n\s*search\.\w+211\.org\s*$", re.M)
_START = re.compile(r"\n(?=[^\n]*\boffered (?:at|by) )")
# the printouts come from 211's food pantry search, so every record is a food service by 211's classification; only
# services that plainly are not food are left out
NOT_FOOD = re.compile(r"financial assistance|thrift|veterans? (?:relief|assistance|program)|case management|"
                      r"utility|rent(?:al)? assistance|support services$", re.I)
_ADDRESS = re.compile(r"^(?P<street>.*?),\s*(?P<city>[^,]+),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})(?:-\d{4})?\s*$")


def _text(pdf: Path) -> str:
    from pypdf import PdfReader
    return "\n".join((p.extract_text() or "") for p in PdfReader(str(pdf)).pages)


def _slug(s: str) -> str:
    """A readable id; long ones end in a short hash of the whole text, so two long names never collide."""
    import hashlib
    full = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return full if len(full) <= 60 else f"{full[:50].rstrip('-')}-{hashlib.sha1(full.encode()).hexdigest()[:8]}"


def parse_record(block: str, source: str = "wa211") -> RawRecord | None:
    lines = [" ".join(l.replace("\xa0", " ").split()) for l in block.strip().splitlines() if l.strip()]
    k = next((i for i, l in enumerate(lines) if _FIELD.match(l)), len(lines))
    if k < 2:
        return None
    head = " ".join(lines[:k - 1])
    program = lines[k - 1]
    m = re.match(r"^(?P<pre>.*?)\boffered (?P<how>at|by) (?P<who>.+)$", head)
    if not m:
        return None
    pre, who = m.group("pre").strip(), m.group("who").strip()
    agency, site = (who.split(" at ", 1) + [""])[:2] if m.group("how") == "by" else (who, "")
    fields: dict[str, str] = {}
    key = None
    for line in lines[k:]:
        f = _FIELD.match(line)
        if f:
            key = f.group(1)
            fields[key] = f.group(2).strip()
        elif key:
            fields[key] = (fields[key] + " " + line).strip()
    addr = fields.get("Address", "")
    a = _ADDRESS.match(addr)
    street, city, state, zipcode = ((a.group("street"), a.group("city"), a.group("state"), a.group("zip")) if a
                                    else (addr, "", "", ""))
    rec = RawRecord(source=source, source_id="", agency=agency.strip(), site=site.strip(),
                    program=(f"{pre} {program}".strip() if pre and pre.lower() not in program.lower() else program),
                    address=street.strip(" ,"), city=city.strip(), state=state, zipcode=zipcode,
                    phone=fields.get("Phone", ""), email=fields.get("Email", ""), website=fields.get("Website", ""),
                    hours_text=fields.get("Hours", ""))
    rec.source_id = _slug("|".join([rec.agency, rec.site, rec.program, rec.zipcode or rec.city]))
    return rec


def read(folder: str | Path, source: str = "wa211") -> tuple[list[RawRecord], dict]:
    """(food records, report) from every PDF in the folder; duplicates across printouts are kept once."""
    pdfs = sorted(Path(folder).glob("*.pdf"))
    blocks: list[str] = []
    for pdf in pdfs:
        text = _HEADER.sub("", _FOOTER.sub("", _text(pdf)))
        blocks += [b for b in _START.split("\n" + text) if "offered" in b]
    recs, unreadable, not_food, seen = [], 0, [], set()
    for b in blocks:
        r = parse_record(b, source)
        if r is None:
            unreadable += 1
            continue
        if NOT_FOOD.search(r.program) and not re.search(r"food|pantry|grocer|meal", r.program, re.I):
            not_food.append(f"{r.program} ({r.agency})")
            continue
        if r.source_id in seen:
            continue
        seen.add(r.source_id)
        recs.append(r)
    return recs, {"files": [p.name for p in pdfs], "blocks": len(blocks), "unreadable": unreadable,
                  "not_food": not_food, "records": len(recs)}


def main(argv=None) -> int:
    """Converter: a folder of 211 printout PDFs -> the standard 211 CSV the pipeline takes (csv211.COLUMNS).

        python -m foodpath.ingestion.states.sources.wa211_pdf PDF_FOLDER OUT.csv
    """
    import argparse

    from .csv211 import write
    p = argparse.ArgumentParser(description=main.__doc__.split("\n\n")[0])
    p.add_argument("folder")
    p.add_argument("out")
    a = p.parse_args(argv)
    recs, rep = read(a.folder)
    write(recs, a.out)
    print(f"{len(recs)} food records from {len(rep['files'])} PDFs -> {a.out}; left out (not food): {len(rep['not_food'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
