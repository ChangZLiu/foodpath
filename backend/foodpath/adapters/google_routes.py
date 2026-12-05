"""TravelPort on the Google Maps Platform Routes API, in place of OpenTripPlanner (adapters/otp.py).

* Walking, and biking / driving when the person can use them: one Compute Route Matrix call per mode, from the person's
  starting point to every place (durations only).
* Public transit: one Compute Routes call per place, which gives what the plan shows: the bus lines, transfers, the walk
  to and from the stops and the wait for the first bus. Door to door from the departure time, waiting included.
* A long walk with no bus that day (South Bend's buses do not run on Sundays): the next days at 10:00, as with OTP.
* Anything Google cannot route, or a slow or failing call, keeps the distance estimate (core/travel.estimate) and is
  marked estimated: travel times never block a plan.

The key comes from GOOGLE_MAPS_API_KEY, a file named by GOOGLE_MAPS_API_KEY_FILE (local runs) or a Secrets Manager secret
named by GOOGLE_MAPS_API_KEY_SECRET_ARN (deployed). It needs the Routes API enabled. It is never logged.

Google's terms: results are shown with "Google Maps" attribution and are not stored beyond the plan they were made for.
Costs are per route element (see Google's pricing): transit details and the matrix are billed separately."""
from __future__ import annotations

import asyncio
import datetime as dt
from pathlib import Path

import httpx

from foodpath.core.geo import miles
from foodpath.core.travel import DAY_NAMES, LONG_WALK_MIN, Trip, estimate

MATRIX_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
MATRIX_FIELDS = "originIndex,destinationIndex,duration,condition"
TRANSIT_FIELDS = ("routes.duration,routes.legs.steps.travelMode,routes.legs.steps.staticDuration,"
                  "routes.legs.steps.transitDetails.transitLine.nameShort,routes.legs.steps.transitDetails.transitLine.name,"
                  "routes.legs.steps.transitDetails.stopDetails.departureTime,"
                  "routes.legs.steps.transitDetails.stopDetails.arrivalTime")
OWN = {"bike": "BICYCLE", "drive": "DRIVE"}
LATER_DAYS = 2


def load_api_key(env) -> str:
    if env.get("GOOGLE_MAPS_API_KEY"):
        return env["GOOGLE_MAPS_API_KEY"].strip()
    if env.get("GOOGLE_MAPS_API_KEY_FILE"):
        return Path(env["GOOGLE_MAPS_API_KEY_FILE"]).expanduser().read_text().strip()
    if env.get("GOOGLE_MAPS_API_KEY_SECRET_ARN"):
        import boto3
        return boto3.client("secretsmanager").get_secret_value(SecretId=env["GOOGLE_MAPS_API_KEY_SECRET_ARN"])["SecretString"].strip()
    raise RuntimeError("TRAVEL=google needs GOOGLE_MAPS_API_KEY, GOOGLE_MAPS_API_KEY_FILE or GOOGLE_MAPS_API_KEY_SECRET_ARN")


def _seconds(v) -> float:
    """Google's durations are strings like "754s"."""
    return float(str(v).rstrip("s")) if v not in (None, "") else 0.0


def _when(v: str) -> dt.datetime:
    return dt.datetime.fromisoformat(v.replace("Z", "+00:00"))


def _waypoint(p: tuple[float, float]) -> dict:
    return {"location": {"latLng": {"latitude": p[0], "longitude": p[1]}}}


def _rfc3339(t: dt.datetime) -> str:
    t = t if t.tzinfo else t.astimezone()      # a naive time is local time
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fill_transit(trip: Trip, route: dict | None, depart: dt.datetime) -> bool:
    """The transit route into `trip` (door to door from `depart`, the wait for the first bus included); False when the
    route rides nothing."""
    steps = [s for leg in (route or {}).get("legs", []) for s in leg.get("steps", [])]
    rides = [s for s in steps if s.get("travelMode") == "TRANSIT" and s.get("transitDetails")]
    if not rides:
        return False
    depart = depart if depart.tzinfo else depart.astimezone()
    first, last = rides[0], rides[-1]
    i_first, i_last = steps.index(first), steps.index(last)
    walk_before = sum(_seconds(s.get("staticDuration")) for s in steps[:i_first])
    walk_after = sum(_seconds(s.get("staticDuration")) for s in steps[i_last + 1:])
    try:
        board = _when(first["transitDetails"]["stopDetails"]["departureTime"])
        arrive = _when(last["transitDetails"]["stopDetails"]["arrivalTime"])
        leave = board - dt.timedelta(seconds=walk_before)
        trip.wait_min = max(0, round((leave - depart).total_seconds() / 60))
        trip.transit_min = max(1, round(((arrive - depart).total_seconds() + walk_after) / 60))
    except (KeyError, ValueError):          # no timetable times: Google's own duration, no wait known
        trip.wait_min = 0
        trip.transit_min = max(1, round(_seconds(route.get("duration")) / 60))
    trip.transfers = max(0, len(rides) - 1)
    trip.walk_min_in_transit = round(sum(_seconds(s.get("staticDuration")) for s in steps if s.get("travelMode") == "WALK") / 60)
    trip.routes = [(r["transitDetails"].get("transitLine") or {}).get("nameShort")
                   or (r["transitDetails"].get("transitLine") or {}).get("name") or "Bus" for r in rides]
    return True


class GoogleTravel:
    def __init__(self, api_key: str, *, timeout_s: float = 8.0, deadline_s: float = 15.0, max_inflight: int = 8,
                 client: httpx.AsyncClient | None = None, now=None):
        self.deadline_s = deadline_s
        self._client = client or httpx.AsyncClient(timeout=timeout_s)
        self._headers = {"X-Goog-Api-Key": api_key, "Content-Type": "application/json"}
        self._sem = asyncio.Semaphore(max_inflight)
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))

    @classmethod
    def from_env(cls, env):
        from .otp import EstimatedTravel
        try:
            key = load_api_key(env)
        except Exception as e:     # travel times are optional: a missing key must not stop the API
            print(f"Google routes disabled, travel times estimated: {e}")
            return EstimatedTravel()
        return cls(key, timeout_s=float(env.get("GOOGLE_ROUTES_TIMEOUT_S", "8")),
                   deadline_s=float(env.get("GOOGLE_ROUTES_DEADLINE_S", "15")))

    async def _post(self, url: str, body: dict, fields: str):
        async with self._sem:
            r = await self._client.post(url, json=body, headers={**self._headers, "X-Goog-FieldMask": fields})
        r.raise_for_status()
        return r.json()

    async def _matrix(self, origin, dests, mode: str) -> list[float | None]:
        """Minutes to each place by `mode` (WALK | BICYCLE | DRIVE); None where there is no route."""
        rows = await self._post(MATRIX_URL, {"origins": [{"waypoint": _waypoint(origin)}],
                                             "destinations": [{"waypoint": _waypoint(d)} for d in dests],
                                             "travelMode": mode}, MATRIX_FIELDS)
        out: list[float | None] = [None] * len(dests)
        for e in rows if isinstance(rows, list) else []:
            i = e.get("destinationIndex", 0)
            if 0 <= i < len(dests) and e.get("condition") == "ROUTE_EXISTS" and "duration" in e:
                out[i] = round(_seconds(e["duration"]) / 60)
        return out

    async def _transit(self, a, b, depart: dt.datetime) -> dict | None:
        depart = max(depart if depart.tzinfo else depart.astimezone(), self._now())    # Google plans no past trips
        body = {"origin": _waypoint(a), "destination": _waypoint(b), "travelMode": "TRANSIT",
                "departureTime": _rfc3339(depart), "transitPreferences": {"routingPreference": "LESS_WALKING"}}
        data = await self._post(ROUTES_URL, body, TRANSIT_FIELDS)
        return ((data or {}).get("routes") or [None])[0]

    async def _transit_trip(self, trip: Trip, a, b, depart: dt.datetime, fallback: Trip) -> None:
        start = max(depart if depart.tzinfo else depart.astimezone(), self._now())
        try:
            if fill_transit(trip, await self._transit(a, b, start), start):
                return
        except Exception:   # noqa: BLE001 - the walk is still known
            pass
        if trip.walk_min is None or trip.walk_min <= LONG_WALK_MIN:
            return
        for ahead in range(1, LATER_DAYS + 1):        # a long walk and no bus that day: the next days' first
            later = (depart + dt.timedelta(days=ahead)).replace(hour=10, minute=0)
            try:
                route = await self._transit(a, b, later)
            except Exception:   # noqa: BLE001
                break
            if fill_transit(trip, route, later):
                trip.transit_day = DAY_NAMES[later.weekday()]
                return
        trip.transit_min = fallback.transit_min or round(6 * miles(a, b))
        trip.transit_estimated = True

    async def _all(self, origin, dests, depart, modes, trips: list[Trip]) -> None:
        own = [m for m in OWN if m in modes]
        walks, *rides = await asyncio.gather(self._matrix(origin, dests, "WALK"),
                                             *(self._matrix(origin, dests, OWN[m]) for m in own), return_exceptions=True)
        fallbacks = [estimate(origin, d, modes) for d in dests]
        for i, t in enumerate(trips):
            t.walk_min = (walks[i] if not isinstance(walks, BaseException) and walks[i] is not None else fallbacks[i].walk_min)
            for m, mins in zip(own, rides):
                got = None if isinstance(mins, BaseException) else mins[i]
                setattr(t, f"{m}_min", got if got is not None else getattr(fallbacks[i], f"{m}_min"))
            t.estimated = isinstance(walks, BaseException)
            t.source = "" if t.estimated else "google"
        await asyncio.gather(*(self._transit_trip(t, origin, d, depart, f) for t, d, f in zip(trips, dests, fallbacks)))

    async def trips(self, origin: tuple[float, float], dests: list[tuple[float, float]], depart: dt.datetime,
                    modes: tuple[str, ...] = ()) -> list[Trip]:
        """Every place within `deadline_s` in total; past that (or on any failure) the distance estimates."""
        if not dests:
            return []
        trips = [Trip() for _ in dests]
        try:
            await asyncio.wait_for(self._all(origin, dests, depart, modes, trips), self.deadline_s)
        except Exception:   # noqa: BLE001 - timeout or a failed matrix: what is not filled in yet is estimated
            pass
        out = []
        for t, d in zip(trips, dests):
            if t.walk_min is None:                       # never reached: the estimate as a whole
                out.append(estimate(origin, d, modes))
                continue
            if t.transit_min is None and not t.estimated:
                est = estimate(origin, d, modes)
                if est.transit_min is not None and t.walk_min > LONG_WALK_MIN:
                    t.transit_min, t.transit_estimated = est.transit_min, True
            out.append(t)
        return out
