"""Travel times from the Google Maps Routes API (adapters/google_routes.py), against canned Google replies."""
import datetime as dt
import json

import httpx

from foodpath.adapters.google_routes import GoogleTravel, fill_transit
from foodpath.adapters.otp import EstimatedTravel
from foodpath.app.container import ConfigError, travel
from foodpath.core.travel import Trip

UTC = dt.timezone.utc
DEPART = dt.datetime(2026, 11, 17, 15, 0, tzinfo=UTC)      # a Tuesday
HOME, NEAR, FAR = (41.676, -86.252), (41.680, -86.250), (41.60, -86.10)


def ride(line, board, arrive, walk_before=300, walk_after=120):
    return {"duration": "1800s", "legs": [{"steps": [
        {"travelMode": "WALK", "staticDuration": f"{walk_before}s"},
        {"travelMode": "TRANSIT", "staticDuration": "900s", "transitDetails": {
            "transitLine": {"nameShort": line, "name": "Line " + line},
            "stopDetails": {"departureTime": board, "arrivalTime": arrive}}},
        {"travelMode": "WALK", "staticDuration": f"{walk_after}s"}]}]}


def google(matrix=None, transit=None, seen=None, fail=False):
    def handle(req: httpx.Request):
        body = json.loads(req.content)
        if seen is not None:
            seen.append((str(req.url), req.headers.get("X-Goog-FieldMask"), req.headers.get("X-Goog-Api-Key")))
        if fail:
            return httpx.Response(403, json={"error": {"message": "API key not valid"}})
        if "computeRouteMatrix" in str(req.url):
            return httpx.Response(200, json=(matrix or {}).get(body["travelMode"], []))
        dest = body["destination"]["location"]["latLng"]
        route = (transit or {}).get((dest["latitude"], dest["longitude"], body["departureTime"][:10]))
        return httpx.Response(200, json={"routes": [route]} if route else {})
    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


def test_a_transit_route_is_timed_door_to_door_with_the_wait():
    t = Trip()
    assert fill_transit(t, ride("7", "2026-11-17T15:20:00Z", "2026-11-17T15:35:00Z"), DEPART)
    # leave at 15:15 (5 min walk before boarding at 15:20), off at 15:35, 2 min walk: 37 min, 15 min wait
    assert (t.transit_min, t.wait_min, t.transfers, t.walk_min_in_transit, t.routes) == (37, 15, 0, 7, ["7"])
    assert not fill_transit(Trip(), {"legs": [{"steps": [{"travelMode": "WALK", "staticDuration": "60s"}]}]}, DEPART)


async def test_walk_from_the_matrix_and_the_bus_from_routes():
    seen = []
    matrix = {"WALK": [{"destinationIndex": 0, "duration": "600s", "condition": "ROUTE_EXISTS"},
                       {"destinationIndex": 1, "duration": "7200s", "condition": "ROUTE_EXISTS"}],
              "DRIVE": [{"destinationIndex": 0, "duration": "180s", "condition": "ROUTE_EXISTS"},
                        {"destinationIndex": 1, "condition": "ROUTE_NOT_FOUND"}]}
    transit = {(FAR[0], FAR[1], "2026-11-17"): ride("3", "2026-11-17T15:10:00Z", "2026-11-17T15:50:00Z")}
    g = GoogleTravel("test-key", client=google(matrix, transit, seen), now=lambda: DEPART)
    near, far = await g.trips(HOME, [NEAR, FAR], DEPART, ("drive",))
    assert near.walk_min == 10 and near.drive_min == 3 and near.transit_min is None and not near.estimated
    assert far.walk_min == 120 and far.routes == ["3"] and far.transit_min == 52 and far.drive_min is not None  # estimate
    assert {s[2] for s in seen} == {"test-key"}
    assert {s[1] for s in seen if "Matrix" in s[0]} == {"originIndex,destinationIndex,duration,condition"}


async def test_no_bus_that_day_tries_the_next_days():
    matrix = {"WALK": [{"destinationIndex": 0, "duration": "5400s", "condition": "ROUTE_EXISTS"}]}
    sunday = dt.datetime(2026, 11, 15, 15, 0, tzinfo=UTC)
    transit = {(FAR[0], FAR[1], "2026-11-16"): ride("3", "2026-11-16T10:20:00Z", "2026-11-16T10:50:00Z")}
    g = GoogleTravel("k", client=google(matrix, transit), now=lambda: sunday)
    (t,) = await g.trips(HOME, [FAR], sunday)
    assert t.transit_day == "Monday" and t.routes == ["3"] and t.transit_usable is None


async def test_a_failing_google_keeps_the_distance_estimates():
    g = GoogleTravel("bad", client=google(fail=True), now=lambda: DEPART)
    est = await EstimatedTravel().trips(HOME, [NEAR, FAR], DEPART)
    got = await g.trips(HOME, [NEAR, FAR], DEPART)
    assert [t.walk_min for t in got] == [t.walk_min for t in est] and all(t.estimated for t in got)


def test_the_travel_setting_picks_the_service(tmp_path):
    key = tmp_path / "google.key"
    key.write_text("test-key\n")
    assert isinstance(travel({"TRAVEL": "google", "GOOGLE_MAPS_API_KEY_FILE": str(key)}), GoogleTravel)
    assert isinstance(travel({"TRAVEL": "google"}), EstimatedTravel)       # no key: estimates, never a failed start
    assert isinstance(travel({}), EstimatedTravel)
    try:
        travel({"TRAVEL": "mapquest"})
        raise AssertionError("expected ConfigError")
    except ConfigError:
        pass
