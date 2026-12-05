"""TravelPort on OpenTripPlanner 2 (GTFS GraphQL API, /otp/gtfs/v1): for each place, the walking-only route and the
fastest public-transit itinerary at the departure time, plus the bike and car routes when the person can use them. A place OTP cannot route to (no street link, no service) keeps
the walking estimate from core/travel.estimate, so a slow or down server never blocks a plan: that place's time is
marked estimated.

OTP_URL is the server root (http://localhost:8080 locally, or a tunnel URL); OTP_CREDENTIALS_FILE /
OTP_CREDENTIALS_SECRET_ARN optionally hold {"headers": {...}} (e.g. a Cloudflare Access service token), the same JSON
shape as the self-hosted model's credentials. OTP_URL unset: estimates only (EstimatedTravel)."""
from __future__ import annotations

import asyncio
import datetime as dt

import httpx

from foodpath.core.geo import miles
from foodpath.core.travel import DAY_NAMES, LONG_WALK_MIN, Trip, estimate

QUERY = """query($from: InputCoordinates!, $to: InputCoordinates!, $date: String!, $time: String!, $modes: [TransportMode]) {
  plan(from: $from, to: $to, date: $date, time: $time, transportModes: $modes, numItineraries: 3, walkReluctance: 2.0) {
    itineraries { duration startTime endTime legs { mode duration transitLeg route { shortName longName } } }
  }
}"""
WALK = [{"mode": "WALK"}]
TRANSIT = [{"mode": "TRANSIT"}, {"mode": "WALK"}]
OWN = {"bike": [{"mode": "BICYCLE"}], "drive": [{"mode": "CAR"}]}     # the person's own way there: one route, no timetable


class EstimatedTravel:
    async def trips(self, origin: tuple[float, float], dests: list[tuple[float, float]], depart: dt.datetime,
                    modes: tuple[str, ...] = ()) -> list[Trip]:
        return [estimate(origin, d, modes) for d in dests]


LATER_DAYS = 2      # how many following days are tried for a bus when there is none on the day asked for


def _fill(trip: Trip, transit, depart: dt.datetime) -> bool:
    """The quickest itinerary that rides something, into `trip`; False when there is none."""
    uses_transit = [] if isinstance(transit, BaseException) else [i for i in transit if any(l["transitLeg"] for l in i["legs"])]
    if not uses_transit:
        return False
    # door to door from the departure time: waiting for the first bus counts (OTP's duration starts walking)
    start = depart.timestamp() * 1000
    total = lambda i: (i["endTime"] - start) / 60000 if i.get("endTime") else i["duration"] / 60   # noqa: E731
    best = min(uses_transit, key=total)
    rides = [l for l in best["legs"] if l["transitLeg"]]
    trip.transit_min = round(total(best))
    trip.wait_min = max(0, round((best["startTime"] - start) / 60000)) if best.get("startTime") else 0
    trip.transfers = max(0, len(rides) - 1)
    trip.walk_min_in_transit = round(sum(l["duration"] for l in best["legs"] if l["mode"] == "WALK") / 60)
    trip.routes = [(l.get("route") or {}).get("shortName") or (l.get("route") or {}).get("longName") or l["mode"].title() for l in rides]
    return True


class OtpTravel:
    def __init__(self, base_url: str, headers: dict | None = None, timeout_s: float = 8.0, max_inflight: int = 8,
                 client: httpx.AsyncClient | None = None, deadline_s: float = 15.0):
        self.deadline_s = deadline_s
        self.url = base_url.rstrip("/") + "/otp/gtfs/v1"
        self._client = client or httpx.AsyncClient(timeout=timeout_s, headers=headers or {})
        self._sem = asyncio.Semaphore(max_inflight)

    @classmethod
    def from_env(cls, env) -> "OtpTravel | EstimatedTravel":
        if not env.get("OTP_URL"):
            return EstimatedTravel()
        headers = {}
        if env.get("OTP_CREDENTIALS_FILE") or env.get("OTP_CREDENTIALS_SECRET_ARN"):
            from .llm_selfhosted import load_credentials
            try:
                headers = load_credentials({"SELFHOSTED_CREDENTIALS_FILE": env.get("OTP_CREDENTIALS_FILE", ""),
                                            "SELFHOSTED_CREDENTIALS_SECRET_ARN": env.get("OTP_CREDENTIALS_SECRET_ARN", "")})["headers"]
            except Exception as e:     # travel times are optional: a missing or placeholder secret must not stop the API
                print(f"OTP disabled, travel times estimated: {e}")
                return EstimatedTravel()
        return cls(env["OTP_URL"], headers, timeout_s=float(env.get("OTP_TIMEOUT_S", "8")),
                   deadline_s=float(env.get("OTP_DEADLINE_S", "15")))

    async def _plan(self, a, b, depart: dt.datetime, modes) -> list[dict]:
        variables = {"from": {"lat": a[0], "lon": a[1]}, "to": {"lat": b[0], "lon": b[1]}, "modes": modes,
                     "date": depart.strftime("%Y-%m-%d"), "time": depart.strftime("%H:%M")}
        async with self._sem:
            r = await self._client.post(self.url, json={"query": QUERY, "variables": variables})
        r.raise_for_status()
        body = r.json()
        if body.get("errors"):
            raise ValueError(str(body["errors"])[:200])
        return ((body.get("data") or {}).get("plan") or {}).get("itineraries") or []

    async def _trip(self, a, b, depart: dt.datetime, modes: tuple[str, ...] = ()) -> Trip:
        fallback = estimate(a, b, modes)
        own = [m for m in OWN if m in modes]
        walk, transit, *rides = await asyncio.gather(self._plan(a, b, depart, WALK), self._plan(a, b, depart, TRANSIT),
                                                     *(self._plan(a, b, depart, OWN[m]) for m in own), return_exceptions=True)
        if isinstance(walk, BaseException) and isinstance(transit, BaseException):
            return fallback
        trip = Trip()
        for m, its in zip(own, rides):
            its = [] if isinstance(its, BaseException) else its
            setattr(trip, f"{m}_min", round(min(i["duration"] for i in its) / 60) if its else getattr(fallback, f"{m}_min"))
        walk_its = [] if isinstance(walk, BaseException) else walk
        trip.walk_min = round(min(i["duration"] for i in walk_its) / 60) if walk_its else fallback.walk_min
        if _fill(trip, transit, depart) or trip.walk_min is None or trip.walk_min <= LONG_WALK_MIN:
            return trip
        # a long walk and no bus that day (South Bend has none on Sundays): the next days' first, then a guess
        for ahead in range(1, LATER_DAYS + 1):
            later = (depart + dt.timedelta(days=ahead)).replace(hour=10, minute=0)
            try:
                its = await self._plan(a, b, later, TRANSIT)
            except Exception:   # noqa: BLE001 - the walk is already known
                break
            if _fill(trip, its, later):
                trip.transit_day = DAY_NAMES[later.weekday()]
                return trip
        trip.transit_min = fallback.transit_min or round(6 * miles(a, b))
        trip.transit_estimated = True
        return trip

    async def trips(self, origin: tuple[float, float], dests: list[tuple[float, float]], depart: dt.datetime,
                    modes: tuple[str, ...] = ()) -> list[Trip]:
        """All places within `deadline_s` in total; a place not timed by then keeps its estimate."""
        tasks = [asyncio.ensure_future(self._trip(origin, d, depart, modes)) for d in dests]
        await asyncio.wait(tasks, timeout=self.deadline_s)
        out = []
        for d, t in zip(dests, tasks):
            if t.done() and not t.cancelled() and t.exception() is None:
                out.append(t.result())
            else:
                t.cancel()
                out.append(estimate(origin, d, modes))
        return out
