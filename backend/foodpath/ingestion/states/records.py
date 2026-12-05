"""The record every source adapter produces, and the normalizers the join uses to compare records across sources."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass
class RawRecord:
    """One food service at one place, as one source lists it."""
    source: str                      # "wa211", "osm", ...
    source_id: str                   # stable within the source
    agency: str = ""                 # who runs it ("St Vincent de Paul District Council of Spokane")
    site: str = ""                   # where, when the agency has several ("Mary Queen")
    program: str = ""                # the service ("Food Pantry")
    address: str = ""                # street line
    city: str = ""
    state: str = ""                  # two-letter code
    zipcode: str = ""
    phone: str = ""
    email: str = ""
    website: str = ""
    hours_text: str = ""             # as the source words it
    lat: float | None = None
    lon: float | None = None
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "RawRecord":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


# ----- normalizers for matching across sources -----
_STREET = {"street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "boulevard": "blvd", "lane": "ln", "court": "ct",
           "place": "pl", "highway": "hwy", "parkway": "pkwy", "circle": "cir", "terrace": "ter", "way": "way",
           "north": "n", "south": "s", "east": "e", "west": "w", "northeast": "ne", "northwest": "nw", "southeast": "se",
           "southwest": "sw", "suite": "", "ste": "", "unit": "", "building": "", "bldg": "", "room": "", "apt": ""}
_NAME_STOP = {"the", "of", "at", "and", "inc", "food", "bank", "pantry", "church", "community", "center", "program",
              "services", "service", "ministries", "ministry", "foodbank", "a"}


def phone_key(phone: str) -> str:
    """The 10-digit number, without the country code or an extension ("(425) 392-4123 ext. 102" -> 4253924123)."""
    main = re.split(r"\s*(?:ext\.?|extension|x)\s*\d+\s*$", phone or "", flags=re.I)[0]
    d = re.sub(r"\D", "", main)
    return d[-10:] if len(d) >= 10 else ""


def address_key(street: str, zipcode: str = "") -> str:
    """"605 Road 36" and "605 Rd. 36, Suite 2" match: number + normalized street words + ZIP."""
    words = re.findall(r"[a-z0-9]+", (street or "").lower().split(",")[0])
    out, skip = [], False
    for w in words:
        if w in ("suite", "ste", "unit", "apt", "room", "bldg", "building") or w.startswith("#"):
            skip = True                      # the suite / unit number after it is dropped too
            continue
        if skip:
            skip = False
            continue
        out.append(_STREET.get(w, w))
    return " ".join(w for w in out if w) + (f" {zipcode[:5]}" if zipcode else "")


def name_tokens(*names: str) -> set[str]:
    return {w for n in names for w in re.findall(r"[a-z0-9]+", (n or "").lower()) if w not in _NAME_STOP and len(w) > 1}


def name_similarity(a: set[str], b: set[str]) -> float:
    return len(a & b) / max(1, min(len(a), len(b))) if a and b else 0.0


def site_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    return u if u.startswith("http") else f"https://{u}"


# ----- 211 short hours: "M-F, 9am-5pm." "T, Th, 10am-noon." "4th W of the month, 2pm-4pm" -----
_DAY = {"m": "mon", "mo": "mon", "mon": "mon", "t": "tue", "tu": "tue", "tue": "tue", "tues": "tue", "w": "wed", "we": "wed",
        "wed": "wed", "th": "thu", "thu": "thu", "thur": "thu", "thurs": "thu", "r": "thu", "f": "fri", "fr": "fri",
        "fri": "fri", "sa": "sat", "sat": "sat", "su": "sun", "sun": "sun"}
_ORD = {"1st": 1, "2nd": 2, "3rd": 3, "4th": 4, "5th": 5, "last": -1, "first": 1, "second": 2, "third": 3, "fourth": 4}
_TIME = r"(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)?|noon|midnight)"
_RANGE = re.compile(rf"({_TIME})\s*[-–]\s*({_TIME})", re.I)
_SKIP = re.compile(r"donation|office|thrift|clothing only|volunteer|drop[- ]off|closed|deliver", re.I)


def _minutes(t: str, mer: str | None) -> int | None:
    t = t.strip().lower()
    if t == "noon":
        return 720
    if t == "midnight":
        return 1440
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", t)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3) or mer
    if h > 12 or mi > 59:
        return None
    if ap == "pm" and h != 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return h * 60 + mi


def _span(a: str, b: str) -> tuple[int, int] | None:
    """"3:30-5pm" -> 15:30-17:00: a start without am/pm takes the end's, unless that would start after the end."""
    mer_b = (re.search(r"(am|pm)", b, re.I) or [None])[0]
    end = _minutes(b, None)
    if end is None:
        return None
    start = _minutes(a, mer_b.lower() if mer_b and not re.search(r"am|pm|noon|midnight", a, re.I) else None)
    if start is not None and start >= end and not re.search(r"am|pm", a, re.I) and mer_b and mer_b.lower() == "pm":
        start = _minutes(a, "am")
    if start is None or not start < end:
        return None
    return start, end


def _days(text: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"[,&/]|\band\b|\s+", text.strip()):
        part = part.strip(" .").lower()
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            if a in _DAY and b in _DAY:
                i, j = DAYS.index(_DAY[a]), DAYS.index(_DAY[b])
                out += list(DAYS[i:j + 1]) if i <= j else list(DAYS[i:]) + list(DAYS[:j + 1])
                continue
            return []
        if part not in _DAY:
            return []
        out.append(_DAY[part])
    return list(dict.fromkeys(out))


def parse_hours(text: str) -> tuple[list[tuple[str, int, int]], list[tuple[str, int, int, tuple[int, ...]]]]:
    """(weekly windows, monthly windows) from 211's short hours. Segments it cannot read are left to hours_text."""
    weekly, monthly = [], []
    for seg in re.split(r";|\.\s", text or ""):
        seg = seg.strip(" .")
        if not seg or _SKIP.search(seg):
            continue
        seg = re.sub(r"^[A-Za-z][A-Za-z /-]{1,24}:\s*", "", seg)            # "Distribution:", "Drop-in:", "Pantry:"
        m = re.match(r"^((?:(?:1st|2nd|3rd|4th|5th|last|first|second|third|fourth)\s*(?:,|and|&)?\s*)+)\s*([A-Za-z]+)"
                     r"(?:\s+of (?:the|each|every) month)?,?\s*(.*)$", seg, re.I)
        if m:
            weeks = tuple(sorted({_ORD[w.lower()] for w in re.findall(r"1st|2nd|3rd|4th|5th|last|first|second|third|fourth", m.group(1), re.I)}))
            day = _DAY.get(m.group(2).lower())
            for a, b in _RANGE.findall(m.group(3)):
                sp = _span(a, b)
                if day and sp:
                    monthly.append((day, sp[0], sp[1], weeks))
            continue
        first = _RANGE.search(seg)
        if not first:
            continue
        days = _days(seg[:first.start()].strip(" ,"))
        if not days:
            continue
        for a, b in _RANGE.findall(seg[first.start():]):
            sp = _span(a, b)
            if sp:
                weekly += [(d, sp[0], sp[1]) for d in days]
    return list(dict.fromkeys(weekly)), list(dict.fromkeys(monthly))
