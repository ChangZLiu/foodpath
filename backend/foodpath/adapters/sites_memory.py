"""v1 SiteRepository: the normalized sites file loaded into memory (design D7). Matching semantics are ported from
HoosierHelp `tools/indiana211.py` (hard AND filters across fields, OR within a field, same scoring and ordering)
so search results equal the benchmark's."""
from __future__ import annotations

import datetime as dt
import gzip
import json
import threading
import time
from pathlib import Path

from foodpath.core.geo import Gazetteer, miles
from foodpath.core.travel import TZ
from foodpath.core.engine.vocab import with_address_proofs
from foodpath.core.models import SearchProgram, Site, Vocabulary

NO_DOCUMENT_VALUES = {"empty", "none", "varies"}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _norm(value: str) -> str:
    return value.lower().strip().replace(".", "").replace("-", "_").replace(" ", "_")


def _exact_any(requested, available) -> bool:
    return bool({_norm(x) for x in requested} & {_norm(x) for x in available})


def _hhmm(value) -> int | None:
    parts = str(value or "").strip().split(":")
    if len(parts) != 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    return h * 60 + m if 0 <= h <= 23 and 0 <= m <= 59 else None


def _schedule_request(value: dict) -> dict:
    if not isinstance(value, dict):
        return {}
    if value.get("requires_24_hours") is True:
        return {"requires_24_hours": True}
    day = _norm(str(value.get("day", "")))[:3]
    if day not in DAYS:
        return {}
    start, end, t = _hhmm(value.get("start_time")), _hhmm(value.get("end_time")), _hhmm(value.get("time"))
    if start == 0 and end == 1439 and t is None:
        return {}
    out = {"day": day}
    if start is not None and end is not None and start == end:
        out["time_minute"] = start
    elif start is not None and end is not None and start < end:
        out["start_minute"], out["end_minute"] = start, end
    elif t is not None:
        out["time_minute"] = t
    return out


MIN_VISIT_MIN = 30      # a time window asked for matches a place open at least this long inside it


def _is_24h(w) -> bool:
    return w[1] == 0 and w[2] >= 1440


def _window_ok(w, sch: dict) -> bool:
    if w[0] != sch.get("day"):
        return False
    if _is_24h(w):
        return True
    if sch.get("time_minute") is not None:
        return w[1] <= sch["time_minute"] <= w[2]
    if sch.get("start_minute") is None or sch.get("end_minute") is None:
        return True
    # "between 9 and 1" is when the person can go: the place must be open long enough inside it (30 minutes, or all
    # of a shorter opening), not for the whole span (that left only places listed as open all day, seen in the
    # evaluation: a pantry open 10-12 was dropped for a 9-1 request)
    overlap = min(w[2], sch["end_minute"]) - max(w[1], sch["start_minute"])
    return overlap > 0 and overlap >= min(MIN_VISIT_MIN, w[2] - w[1])


def on_date(sch: dict, today: dt.date) -> dt.date | None:
    """The date a day-only request means: the next such weekday, today included ("Tuesday" on a Tuesday means today)."""
    day = sch.get("day")
    if day not in DAYS:
        return None
    return today + dt.timedelta(days=(DAYS.index(day) - today.weekday()) % 7)


def week_of_month(d: dt.date) -> tuple[int, bool]:
    """(1-5, is the last such weekday of the month)."""
    return (d.day - 1) // 7 + 1, (d + dt.timedelta(days=7)).month != d.month


def _monthly_ok(w, on: dt.date) -> bool:
    nth, last = week_of_month(on)
    return (not w[4] or on.month in w[4]) and (nth in w[3] or (last and -1 in w[3]))


def _schedule_ok(site: Site, sch: dict, today: dt.date, now_minute: int | None = None) -> bool:
    """Weekly windows as before; a monthly window counts only if the date asked for is one of its weeks; a one-off
    date only on that date. With no day asked: monthly places pass, one-off events only if still to come.
    `now_minute` (Indiana local time): a request for today with no time keeps only windows that have not ended yet, so a
    pantry that closed at 11 am is not offered at 2 pm."""
    if not sch:
        return bool(site.windows or site.monthly or not site.dates) or any(d >= today.isoformat() for d, _, _ in site.dates)
    if sch.get("requires_24_hours"):
        return any(_is_24h(w) for w in site.windows)
    on = on_date(sch, today)
    timed = any(sch.get(k) is not None for k in ("time_minute", "start_minute", "end_minute"))
    cut = now_minute if now_minute is not None and on == today and not timed else None
    left = lambda w: cut is None or _is_24h(w) or w[2] > cut   # noqa: E731 - still open, or opens later today
    if any(_window_ok(w, sch) and left(w) for w in site.windows):
        return True
    if on is None:
        return False
    if any(_window_ok(w[:3], sch) and _monthly_ok(w, on) and left(w[:3]) for w in site.monthly):
        return True
    return any(d == on.isoformat() and _window_ok((sch["day"], s, e), sch) and left((sch["day"], s, e)) for d, s, e in site.dates)


def _serves_any(groups, stated) -> bool:
    """A site's eligibility lists the groups it serves, any one of them enough ("seniors, people with a disability or
    low income"; schools: "families, youth"): it fits a person in one of them, or anyone when it lists none. Not all of
    them at once (seen in the evaluation: a senior was kept from a pantry 0.1 miles away that also serves low income)."""
    req = {_norm(v) for v in groups if _norm(v) not in {"none", "unknown", "empty", "varies", ""}}
    return not req or bool(req & {_norm(v) for v in stated})


def _requirements_ok(required, available, ignored: set[str]) -> bool:
    req = {_norm(v) for v in required if _norm(v) not in ignored}
    return not req or req <= {_norm(v) for v in available}


def match(site: Site, p: SearchProgram, sch: dict, today: dt.date | None = None, now_minute: int | None = None) -> float | None:
    """Score of a site for a program, or None when a hard filter fails. `today` (Indiana) places monthly and one-off
    schedules, `now_minute` drops today's windows that are over; places not confirmed recently (status "unclear") rank
    just below confirmed ones."""
    today = today or dt.datetime.now(TZ).date()
    score = -0.5 if site.status == "unclear" else 0.0
    if p.service_categories:
        if not _exact_any(p.service_categories, site.categories):
            return None
        score += 3.0
    if not _schedule_ok(site, sch, today, now_minute):
        return None
    if sch:
        score += 2.0
    if p.counties or p.cities or p.zipcodes:
        hit = False
        if p.counties and _exact_any(p.counties, site.counties):
            score, hit = score + 2.0, True
        if p.cities and _exact_any(p.cities, (site.city,)):
            score, hit = score + 1.0, True
        if p.zipcodes and _exact_any(p.zipcodes, (site.zipcode,)):
            score, hit = score + 1.0, True
        if not hit:
            return None
    if p.intake_methods:
        if not _exact_any(p.intake_methods, site.intake_methods):
            return None
        score += 1.0
    docs = [d for d in p.available_documents if _norm(d) not in NO_DOCUMENT_VALUES | {"unknown"}]
    if p.no_documents and not docs:
        # no papers at all: a place that asks for any is not a match (seen in the evaluation: a person with no ID was
        # sent to a pantry asking for a photo ID and proof of income)
        if any(_norm(d) not in NO_DOCUMENT_VALUES | {"unknown"} for d in site.document_requirements):
            return None
        score += 1.0
    elif docs:
        if not _requirements_ok(site.document_requirements, with_address_proofs(docs), NO_DOCUMENT_VALUES):
            return None
        score += 1.0
    elig = [e for e in p.eligibility if _norm(e) not in NO_DOCUMENT_VALUES | {"unknown"}]
    if elig:
        if not _serves_any(site.eligibility, elig):
            return None
        score += 1.0
    return score


class MemorySites:
    def __init__(self, sites: list[Site], version: str):
        self._load(sites, version)

    def _load(self, sites: list[Site], version: str) -> None:
        self.sites = list(sites)
        self.by_id = {s.site_id: s for s in self.sites}
        self._version = version
        self._vocab = Vocabulary(categories=tuple(sorted({c for s in self.sites for c in s.categories})),
                                 counties=frozenset(c.upper() for s in self.sites for c in s.counties),
                                 cities=frozenset(s.city.upper() for s in self.sites if s.city))

    # ----- port -----
    def search(self, program: SearchProgram, limit: int = 10, near: tuple[float, float] | None = None,
               today: dt.date | None = None, now: dt.datetime | None = None) -> list[Site]:
        """`today`/`now`: the Indiana date and time searched from (now when neither is given; a `today` alone, as in
        tests, has no time of day, so nothing is dropped for being over)."""
        sch = _schedule_request(program.schedule)
        if now is None and today is None:
            now = dt.datetime.now(TZ)
        now = now.astimezone(TZ) if now is not None else None
        today = today or now.date()
        now_minute = now.hour * 60 + now.minute if now is not None and now.date() == today else None
        scored = [(sc, s) for s in self.sites if (sc := match(s, program, sch, today, now_minute)) is not None]
        if near is not None:
            gaz = Gazetteer.default()
            far = float("inf")
            scored.sort(key=lambda x: (-x[0], miles(near, p) if (p := gaz.site_point(x[1])) else far, x[1].name.lower(), x[1].site_id))
        else:
            scored.sort(key=lambda x: (-x[0], x[1].name.lower(), x[1].site_id))
        return [s for _, s in scored[:max(1, min(20, int(limit)))]]

    def get(self, site_id: str) -> Site | None:
        return self.by_id.get(site_id)

    def vocabulary(self) -> Vocabulary:
        return self._vocab

    def version(self) -> str:
        return self._version

    # ----- loading -----
    @staticmethod
    def parse(blob: bytes) -> tuple[list[Site], str]:
        if blob[:2] == b"\x1f\x8b":
            blob = gzip.decompress(blob)
        doc = json.loads(blob)
        return [Site.from_dict(d) for d in doc["sites"]], str(doc["version"])

    @classmethod
    def from_file(cls, path: str | Path) -> "MemorySites":
        return cls(*cls.parse(Path(path).read_bytes()))

    @classmethod
    def from_env(cls, env) -> "MemorySites":
        uri = env.get("SITES_URI") or env.get("SITES_S3_URI", "")
        if uri.startswith("s3://"):
            return S3RefreshingSites(uri, refresh_s=int(env.get("SITES_REFRESH_S", "300")))
        return cls.from_file(uri)


class S3RefreshingSites(MemorySites):
    """Loads `<prefix>/current` (a pointer naming the current versioned file) once per instance and re-checks the
    pointer every few minutes (design 6.3 step 3). Refresh is lazy, on the request path, and never blocks on failure."""

    def __init__(self, uri: str, refresh_s: int = 300):
        import boto3
        self.s3 = boto3.client("s3")
        self.bucket, _, self.prefix = uri[5:].partition("/")
        self.prefix = self.prefix.rstrip("/")
        self.refresh_s = refresh_s
        self._lock = threading.Lock()
        self._checked = 0.0
        self._load(*self._fetch())

    def _fetch(self) -> tuple[list[Site], str]:
        pointer = self.s3.get_object(Bucket=self.bucket, Key=f"{self.prefix}/current")["Body"].read().decode().strip()
        body = self.s3.get_object(Bucket=self.bucket, Key=f"{self.prefix}/{pointer}")["Body"].read()
        self._checked = time.monotonic()
        return self.parse(body)

    def _maybe_refresh(self) -> None:
        if time.monotonic() - self._checked < self.refresh_s or not self._lock.acquire(blocking=False):
            return
        try:
            pointer = self.s3.get_object(Bucket=self.bucket, Key=f"{self.prefix}/current")["Body"].read().decode().strip()
            self._checked = time.monotonic()
            if pointer != f"{self._version}.json.gz":
                self._load(*self._fetch())
        except Exception:
            self._checked = time.monotonic()   # keep serving the loaded version
        finally:
            self._lock.release()

    def search(self, program: SearchProgram, limit: int = 10, near: tuple[float, float] | None = None,
               today: dt.date | None = None, now: dt.datetime | None = None) -> list[Site]:
        self._maybe_refresh()
        return super().search(program, limit, near, today, now)
