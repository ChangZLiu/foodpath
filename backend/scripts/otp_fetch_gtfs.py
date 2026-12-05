"""Downloads the transit timetables (GTFS) OpenTripPlanner needs for Indiana into otp/graph/.

Feeds come from the Mobility Database catalog (files.mobilitydatabase.org/feeds_v2.csv): every GTFS feed located in
Indiana, plus feeds that serve it from across a state line (South Shore Line, TARC Louisville). Each is fetched from the
catalog's own mirror (<id>/latest.zip: agencies' original links often move) and kept only when its service dates cover
the build day plus --days; an expired feed would build fine and then find no buses. Prints what was kept and why not.
Feeds downloaded by hand (IndyGo: its current file is on indygo.net's developer page, behind its terms of use) go in
otp/extra/ as any .zip and are checked and copied the same way.

    python scripts/otp_fetch_gtfs.py [--days 30]
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

CATALOG = "https://files.mobilitydatabase.org/feeds_v2.csv"
MIRROR = "https://files.mobilitydatabase.org/{id}/latest.zip"
CROSS_BORDER = ("South Shore Line", "Transit Authority of River City")
OUT = Path(__file__).resolve().parents[1] / "otp" / "graph"
EXTRA = OUT.parent / "extra"


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "FoodPath OTP setup"})
    return urllib.request.urlopen(req, timeout=180).read()


def service_range(blob: bytes) -> tuple[dt.date, dt.date] | None:
    """First and last service day from calendar.txt and calendar_dates.txt (added days only)."""
    days: list[str] = []
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = {n.rsplit("/", 1)[-1]: n for n in z.namelist()}
        if "calendar.txt" in names:
            for r in csv.DictReader(io.TextIOWrapper(z.open(names["calendar.txt"]), "utf-8-sig")):
                days += [r.get("start_date", ""), r.get("end_date", "")]
        if "calendar_dates.txt" in names:
            for r in csv.DictReader(io.TextIOWrapper(z.open(names["calendar_dates.txt"]), "utf-8-sig")):
                if r.get("exception_type", "").strip() == "1":
                    days.append(r.get("date", ""))
    days = sorted(d.strip() for d in days if len(d.strip()) == 8 and d.strip().isdigit())
    if not days:
        return None
    parse = lambda s: dt.date(int(s[:4]), int(s[4:6]), int(s[6:]))   # noqa: E731
    return parse(days[0]), parse(days[-1])


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--days", type=int, default=30, help="the feed must still run this many days after today")
    a = p.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(io.StringIO(fetch(CATALOG).decode("utf-8"))))
    feeds = [r for r in rows if r.get("data_type") == "gtfs" and not r.get("redirect.id")
             and (r.get("location.subdivision_name") == "Indiana" or any(r.get("provider", "").startswith(c) for c in CROSS_BORDER))]
    today = dt.date.today()
    need = today + dt.timedelta(days=a.days)
    for old in OUT.glob("*.gtfs.zip"):
        old.unlink()
    kept = 0
    for r in sorted(feeds, key=lambda r: r["provider"]):
        name = r["provider"][:60]
        try:
            blob = fetch(MIRROR.format(id=r["id"]))
            span = service_range(blob)
        except Exception as e:      # one broken feed must not stop the others
            print(f"  skip  {name}: download failed ({type(e).__name__})")
            continue
        if span is None:
            print(f"  skip  {name}: no service dates")
            continue
        if not (span[0] <= today and span[1] >= need):
            print(f"  skip  {name}: runs {span[0]} to {span[1]}")
            continue
        (OUT / f"{r['id']}.gtfs.zip").write_bytes(blob)
        kept += 1
        print(f"  keep  {name}: runs to {span[1]}")
    for path in sorted(EXTRA.glob("*.zip")):
        span = service_range(path.read_bytes())
        if span and span[0] <= today and span[1] >= need:
            (OUT / f"extra-{path.stem}.gtfs.zip").write_bytes(path.read_bytes())
            kept += 1
            print(f"  keep  {path.name} (otp/extra): runs to {span[1]}")
        else:
            print(f"  skip  {path.name} (otp/extra): runs {span[0]} to {span[1]}" if span else f"  skip  {path.name}: no service dates")
    print(f"{kept} feeds kept in {OUT}")
    return 0 if kept else 1


if __name__ == "__main__":
    sys.exit(main())
