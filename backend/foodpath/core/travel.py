"""How long and how hard it is to get from the starting point to a place, and the travel levels the search widens
through, one confirmed step at a time (no model calls):

    1  40 minutes, by the fastest way the person can use (walking and public transit when they have not said)
    2  an hour
    3  an hour and a half
    4  anywhere in the person's county
    5  the nearby counties (within 30 miles of the starting point: the area searched first)
    6  anywhere in Indiana (a new search, nearest first)
    -- nothing farther: the search ends there.

Times come from a TravelPort: OpenTripPlanner (adapters/otp.py; real walking routes and transit timetables) or, without
one, an estimate from straight-line distance (Trip.estimated), always worded as an estimate.

The ways the person can travel (`modes`: walk, bike, transit, drive; from their answer to MODE_QUESTION or their saved
profile) decide which time counts: the fastest allowed one. No modes, or only walking and transit: the levels above."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import asdict, dataclass, field
from zoneinfo import ZoneInfo

from .geo import miles

TZ = ZoneInfo("America/Indiana/Indianapolis")
LEVEL_MIN = {1: 40, 2: 60, 3: 90}      # the first search reaches 40 minutes; each wider one is asked first
LONG_WALK_MIN = 30          # a longer walk is always shown with a public transit time too ("walk in" is how to apply)
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
COUNTY_LEVEL, NEARBY_LEVEL, STATE_LEVEL = 4, 5, 6
LEVEL_TEXT = {1: "40 minutes on foot or by public transit", 2: "an hour on foot or by public transit",
              3: "an hour and a half on foot or by public transit", 4: "anywhere in your county",
              5: "the nearby counties, about 30 miles from you", 6: "anywhere in Indiana"}
MODES = ("walk", "bike", "transit", "drive")
DEFAULT_MODES = ("walk", "transit")
MODE_WORDS = {"walk": "on foot", "bike": "by bike", "transit": "by public transit", "drive": "by car"}

MODE_QUESTION = "How will you get to the food site?"     # the chips show the ways (and "Not sure")
MODE_REASON = "So the travel times and how far I look fit the way you get around."
MODE_OPTIONS = [{"id": "walk", "label": "Walking"}, {"id": "bike", "label": "Biking"},
                {"id": "transit", "label": "Bus or train"}, {"id": "drive", "label": "Driving or a ride"},
                {"id": "unsure", "label": "Not sure"}]
_MODE_PATTERNS = {"walk": r"\bwalk(?![\s-]*ins?\b)|\bon foot\b|\bby foot\b|\ba pie\b|\bcaminando\b",
                  "bike": r"\bbik(e|es|ing)\b|\bbicycl|\bcycl|\bbici",
                  "transit": r"\bbus(es)?\b|\btrain\b|\btransit\b|\bpublic transport|\btranspot\b|\bautob[uú]s\b|\bcami[oó]n\b",
                  "drive": r"\bdriv|\bcar\b|\bride\b|\blift\b|\buber\b|\blyft\b|\btaxi\b|\bcoche\b|\bcarro\b|\bauto\b|\bme lleva|\bmanej"}
_UNSURE = re.compile(r"\b(not sure|unsure|don'?t know|dunno|idk|no idea|any|whatever|no preference|doesn'?t matter|"
                     r"no s[eé]|cualquier)\b", re.I)
_NOT = re.compile(r"\b(no|not|don'?t|can'?t|cannot|without)\s+(?:a\s+|have\s+a\s+|own\s+a\s+)?(\w+)", re.I)


# words about cars and driving that say nothing about how the person will travel (found in the evaluation's typed
# cases: "I have my driver's license" was read as driving and the travel question was skipped in 14 of 30 cases):
# a licence is a document, a car one sleeps in is a home, a car in the shop is not a way to get there
_NOT_TRAVEL = re.compile(r"\bdriv(?:er'?s?|ing)\s+licen[cs]es?\b|\b(?:sleep|liv|stay)\w*\s+(?:out\s+)?(?:of|in)\s+(?:my|a|the|our)\s+"
                         r"(?:car|truck|van)\b", re.I)
_CAR_DOWN = re.compile(r"\b(?:car|truck|van)(?:'s|\s+is|\s+has)?\s+(?:been\s+)?(?:in\s+the\s+shop|broken|broke\s+down|"
                       r"not\s+working|(?:doesn'?t|won'?t)\s+(?:work|run|start)|towed|repossessed|totaled)\b", re.I)


def read_modes(text: str) -> tuple[str, ...] | None:
    """The ways of travelling an answer names ("bus or walking" -> walk, transit); () for "not sure"; None when the
    answer names none (it is then read as a message of its own). "I don't have a car" does not count as driving, nor do
    a driver's license, a car slept in, or a car in the shop."""
    t = _NOT_TRAVEL.sub(" ", text or "")
    car_down = bool(_CAR_DOWN.search(t))
    t = _CAR_DOWN.sub(" ", t)
    negated = {m.group(2).lower() for m in _NOT.finditer(t)}
    found = tuple(m for m in MODES if re.search(_MODE_PATTERNS[m], t, re.I)
                  and not any(re.fullmatch(_MODE_PATTERNS[m], w, re.I) or re.match(_MODE_PATTERNS[m], w, re.I) for w in negated))
    if car_down and found and not re.search(r"\bdriv|\bride\b|\blift\b|\buber\b|\blyft\b|\btaxi\b", t, re.I):
        found = tuple(m for m in found if m != "drive")
    if found:
        return found
    return () if _UNSURE.search(t) else None


_NEED_RIDE = re.compile(r"\b(need|needs|needed|looking for|get me)\s+(a\s+)?(ride|lift)\b", re.I)


def said_modes(texts) -> tuple[str, ...] | None:
    """The ways of travelling the person already named in their own messages ("I can walk or take the bus"), so the
    travel question is not asked again; None when no message names one ("not sure", "any time" and "I need a ride"
    do not count: the question is asked)."""
    for t in reversed([x for x in texts if x]):
        modes = read_modes(t)
        if modes and not (modes == ("drive",) and _NEED_RIDE.search(t)):
            return modes
    return None


def plain_modes(modes) -> bool:
    """Walking and transit only (or not said): the original levels and wording."""
    return not modes or set(modes) <= set(DEFAULT_MODES)


def level_text(level: int, modes=()) -> str:
    if plain_modes(modes) or level > 3:
        return LEVEL_TEXT[level]
    how = " or ".join(MODE_WORDS[m] for m in MODES if m in modes)
    return {1: f"40 minutes {how}", 2: f"an hour {how}", 3: f"an hour and a half {how}"}[level]


@dataclass
class Trip:
    walk_min: float | None = None            # walking the whole way
    transit_min: float | None = None         # by bus or train, from the departure time to arrival (waits and walks included)
    wait_min: float = 0.0                    # before setting off, until the trip that catches the first bus
    transfers: int = 0
    walk_min_in_transit: float = 0.0         # the walking part of the transit trip: the effort
    routes: list[str] = field(default_factory=list)
    estimated: bool = False                  # no routing service: from straight-line distance
    # no bus on the day asked for: the transit trip is the one on `transit_day` ("Monday"), or, with no route in the
    # timetables at all, a guess from distance (`transit_estimated`). Either is shown, never used for the travel levels.
    transit_day: str = ""
    transit_estimated: bool = False
    bike_min: float | None = None            # looked up only when the person can bike / drive
    drive_min: float | None = None
    source: str = ""                         # the routing service that timed it ("google": shown with its credit)

    @property
    def transit_usable(self) -> float | None:
        return None if self.transit_day or self.transit_estimated else self.transit_min

    @property
    def by_transit(self) -> bool:
        ride = self.transit_usable
        return ride is not None and (self.walk_min is None or ride < self.walk_min)

    @property
    def minutes(self) -> float | None:
        options = [m for m in (self.walk_min, self.transit_usable) if m is not None]
        return min(options) if options else None

    def by(self, mode: str) -> float | None:
        return {"walk": self.walk_min, "bike": self.bike_min, "transit": self.transit_usable, "drive": self.drive_min}[mode]

    def best(self, modes=()) -> tuple[str, float] | None:
        """The fastest of the allowed ways (all of walking and transit when none is said)."""
        allowed = set(modes or DEFAULT_MODES) | ({"walk"} if "transit" in (modes or ()) else set())   # bus riders walk too
        options = [(m, self.by(m)) for m in MODES if m in allowed and self.by(m) is not None]
        return min(options, key=lambda o: o[1]) if options else None

    def minutes_for(self, modes=()) -> float | None:
        b = self.best(modes)
        return b[1] if b else None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Trip":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def estimate(a: tuple[float, float], b: tuple[float, float], modes=()) -> Trip:
    """Without a routing service: streets are ~1.3x the straight line, walking 3 mph, biking 10 mph, driving 25 mph
    plus a few minutes to park; a bus trip is guessed at 6 minutes a mile (about 5 miles in 30 minutes, waiting
    included), and may not exist at all."""
    d = miles(a, b)
    return Trip(walk_min=round(d * 1.3 / 3.0 * 60), transit_min=round(6 * d) if d > 1 else None, estimated=True,
                bike_min=round(d * 1.3 / 10 * 60) if "bike" in modes else None,
                drive_min=round(d * 1.3 / 25 * 60) + 3 if "drive" in modes else None)


def level_of(trip: Trip | None, in_county: bool, in_area: bool = True, modes=()) -> int:
    """`in_area`: in one of the counties within 30 miles of the starting point; `modes`: the ways the person can travel."""
    m = trip.minutes_for(modes) if trip else None
    for level, limit in LEVEL_MIN.items():
        if m is not None and m <= limit:
            return level
    return COUNTY_LEVEL if in_county else NEARBY_LEVEL if in_area else STATE_LEVEL


def departure(schedule: dict | None, now: dt.datetime | None = None) -> dt.datetime:
    """When to look up buses: the day (and time) the person asked for, else now."""
    now = (now or dt.datetime.now(TZ)).astimezone(TZ)
    sch = schedule if isinstance(schedule, dict) else {}
    day = sch.get("day")
    hhmm = sch.get("time") or sch.get("start_time")
    if day not in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
        return now.replace(second=0, microsecond=0)
    ahead = (("mon", "tue", "wed", "thu", "fri", "sat", "sun").index(day) - now.weekday()) % 7
    h, m = (int(x) for x in hhmm.split(":")) if isinstance(hhmm, str) and re.fullmatch(r"\d{1,2}:\d{2}", hhmm) else (10, 0)
    when = (now + dt.timedelta(days=ahead)).replace(hour=h, minute=m, second=0, microsecond=0)
    return when if when > now else when + dt.timedelta(days=7)


def duration(minutes: float) -> str:
    m = round(minutes)
    return f"{m} minutes" if m < 60 else f"{m // 60} h {m % 60} min" if m % 60 else f"{m // 60} hours" if m >= 120 else "1 hour"


def trip_text(trip: Trip, modes=()) -> str:
    about = "about " if trip.estimated else ""
    best = trip.best(modes)
    if best and best[0] in ("bike", "drive"):
        return f"{about}{duration(best[1])} {MODE_WORDS[best[0]]}" + (" (estimated)" if trip.estimated else "")
    if trip.by_transit and "transit" in (modes or DEFAULT_MODES):
        bits = [("Route " if len(trip.routes) == 1 else "Routes ") + ", ".join(trip.routes) if trip.routes else "",
                f"{trip.transfers} transfer{'s' if trip.transfers != 1 else ''}" if trip.transfers else "no transfers",
                f"{round(trip.walk_min_in_transit)} minutes of walking" if trip.walk_min_in_transit else "",
                f"leave in {round(trip.wait_min)} minutes" if trip.wait_min >= 5 else ""]
        extra = ", ".join(b for b in bits if b and not trip.estimated)
        return f"{about}{duration(trip.transit_min)} by public transit" + (f" ({extra})" if extra else "") + \
            (" if a bus runs there (estimated)" if trip.estimated else "")
    walk = f"{about}{duration(trip.walk_min)} on foot" + (" (estimated)" if trip.estimated else "")
    if trip.walk_min is not None and trip.walk_min > LONG_WALK_MIN and trip.transit_min is not None:
        if trip.transit_day:
            route = f", Route{'s' if len(trip.routes) > 1 else ''} {', '.join(trip.routes)}" if trip.routes else ""
            walk += f"; no bus that day, {duration(trip.transit_min)} by public transit on {trip.transit_day}{route}"
        elif trip.transit_estimated:
            walk += f"; no bus route found, about {duration(trip.transit_min)} by public transit if one runs there (estimated)"
    return walk


def relax_question(current: int, nxt: int, name: str, city: str, trip: Trip | None, county: str, modes=()) -> str:
    where = f"{name} in {city}" if city else name
    how = f": {trip_text(trip, modes)}" if trip and trip.minutes_for(modes) is not None else ""
    ask = {COUNTY_LEVEL: f"Should I include places farther away in {county.title()} County, more than an hour from you?",
           NEARBY_LEVEL: "Should I include places in the nearby counties, up to about 30 miles away?",
           STATE_LEVEL: "Should I look anywhere in Indiana, more than 30 miles away?"}.get(nxt, f"Should I include places up to {level_text(nxt, modes)}?")
    closest = f" The closest one is {where}{how}." if name else " Nothing that fits is in the area I searched."
    return f"I couldn't find a place that fits within {level_text(current, modes)}.{closest}\n\n{ask}"


_YES = re.compile(r"^\s*(yes|yeah|yep|yup|sure|ok(ay)?|fine|please|go ahead|do it|s[ií]|that'?s fine|sounds good|alright)\b", re.I)
_NO = re.compile(r"^\s*(no|nope|nah|not really|don'?t|stop)\b", re.I)


def yes_no(text: str) -> bool | None:
    if _NO.search(text):
        return False
    if _YES.search(text):
        return True
    return None
