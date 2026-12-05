"""Travel times and levels: thresholds, OTP response reading (HTTP mocked), and a confirmation before each wider level."""
import datetime as dt

import httpx

from foodpath.adapters.otp import OtpTravel
from foodpath.adapters.sites_memory import MemorySites
from foodpath.core import travel as T
from foodpath.core.config import EngineConfig
from foodpath.core.geo import Gazetteer
from foodpath.core.models import PlanEvent, QuestionEvent, SessionState, Site, StateEvent, StatusEvent
from foodpath.core.turn import handle_turn
from tests.conftest import make_deps


def test_levels_follow_the_quickest_way_there():
    assert T.level_of(T.Trip(walk_min=35), False) == 1                 # the first search reaches 40 minutes
    assert T.level_of(T.Trip(walk_min=75, transit_min=38), False) == 1  # by bus
    assert T.level_of(T.Trip(walk_min=90, transit_min=55), False) == 2
    assert T.level_of(T.Trip(walk_min=120, transit_min=85), False) == 3
    assert T.level_of(T.Trip(walk_min=200), True) == 4
    assert T.level_of(T.Trip(walk_min=200), False) == 5             # a nearby county
    assert T.level_of(T.Trip(walk_min=900), False, in_area=False) == 6


def test_departure_is_the_day_asked_for_else_now():
    wed = dt.datetime(2026, 11, 4, 15, 0, tzinfo=T.TZ)               # a Wednesday afternoon
    assert T.departure({}, wed) == wed
    assert T.departure({"day": "sat"}, wed) == dt.datetime(2026, 11, 7, 10, 0, tzinfo=T.TZ)
    assert T.departure({"day": "wed", "start_time": "09:00"}, wed).day == 11       # this morning is over: next week


def test_replies_and_wording():
    assert T.yes_no("Yes please") is True and T.yes_no("ok") is True and T.yes_no("no thanks") is False
    assert T.yes_no("what about Elkhart?") is None
    q = T.relax_question(1, 2, "Food Pantry", "South Bend", T.Trip(walk_min=45, transit_min=24, transfers=1, walk_min_in_transit=6,
                                                                   routes=["7"]), "ST. JOSEPH")
    assert "within 40 minutes on foot or by public transit" in q and "24 minutes by public transit (Route 7, 1 transfer, 6 minutes of walking)" in q
    assert "up to an hour" in q
    assert "St. Joseph County" in T.relax_question(3, 4, "P", "", None, "ST. JOSEPH")


DEPART_MS = int(dt.datetime(2026, 11, 6, 10, 0, tzinfo=T.TZ).timestamp() * 1000)


async def test_otp_itineraries_become_walk_and_transit_times():
    def otp(req):
        modes = [m["mode"] for m in __import__("json").loads(req.content)["variables"]["modes"]]
        if modes == ["WALK"]:
            its = [{"duration": 2700, "legs": [{"mode": "WALK", "duration": 2700, "transitLeg": False, "route": None}]}]
        else:
            its = [{"duration": 1500, "startTime": DEPART_MS + 10 * 60000, "endTime": DEPART_MS + 35 * 60000, "legs": [{"mode": "WALK", "duration": 240, "transitLeg": False, "route": None},
                                               {"mode": "BUS", "duration": 900, "transitLeg": True, "route": {"shortName": "7"}},
                                               {"mode": "BUS", "duration": 240, "transitLeg": True, "route": {"shortName": "3"}},
                                               {"mode": "WALK", "duration": 120, "transitLeg": False, "route": None}]}]
        return httpx.Response(200, json={"data": {"plan": {"itineraries": its}}})
    port = OtpTravel("http://otp", client=httpx.AsyncClient(transport=httpx.MockTransport(otp)))
    [trip] = await port.trips((41.67, -86.25), [(41.70, -86.23)], dt.datetime(2026, 11, 6, 10, 0, tzinfo=T.TZ))
    assert (trip.walk_min, trip.transit_min, trip.wait_min, trip.transfers, trip.walk_min_in_transit, trip.routes) == (45, 35, 10, 1, 6, ["7", "3"])
    assert not trip.estimated and trip.by_transit


async def test_a_down_server_falls_back_to_an_estimate():
    def down(req):
        raise httpx.ConnectError("down")
    port = OtpTravel("http://otp", client=httpx.AsyncClient(transport=httpx.MockTransport(down)))
    [trip] = await port.trips((41.67, -86.25), [(41.70, -86.23)], dt.datetime(2026, 11, 6, 10, 0, tzinfo=T.TZ))
    assert trip.estimated and trip.walk_min > 0


class FixedTravel:
    """75 min walk / 55 min bus to the pantry, 2 hours on foot to the far one."""
    calls = 0

    async def trips(self, origin, dests, depart, modes=()):
        FixedTravel.calls += 1
        car = "drive" in modes
        return [T.Trip(walk_min=75, transit_min=55, transfers=0, routes=["7"], drive_min=10 if car else None) if abs(d[0] - 41.70) < 0.01
                else T.Trip(walk_min=180, drive_min=50 if car else None) for d in dests]


def _deps():
    sites = MemorySites([Site("bus", "Bus Pantry", ("Food Assistance",), ("ST. JOSEPH",), "South Bend", "46617", intake_methods=("walk_in",),
                              lat=41.70, lon=-86.23, geo_precision="site"),
                         Site("far", "Far Pantry", ("Food Assistance",), ("ST. JOSEPH",), "Walkerton", "46574", intake_methods=("walk_in",),
                              lat=41.46, lon=-86.48, geo_precision="site")], "t")
    deps = make_deps(sites)
    deps.travel = FixedTravel()
    return deps


async def _talk(st, deps, *texts):
    origin = Gazetteer.default().from_phone(41.6762, -86.2520).to_dict()
    out = []
    st.travel_modes, st.cooking = st.travel_modes or ["walk", "transit"], st.cooking or "cook"    # answered: the levels are tested
    for text in texts:
        evs = [e async for e in handle_turn(st, text, deps, EngineConfig(), origin=origin)]
        out.append(next(e for e in evs if not isinstance(e, (StatusEvent, StateEvent))))
    return out


async def test_each_wider_level_is_confirmed_before_it_is_used():
    deps, st = _deps(), SessionState.new("t" * 32)
    *_, ask = await _talk(st, deps, "I need food", "walk in, any day", "no preference")
    assert isinstance(ask, QuestionEvent) and ask.qid == "travel:2" and [o["id"] for o in ask.options] == ["yes", "no"]
    assert "Bus Pantry" in ask.text and "55 minutes by public transit" in ask.text
    calls = FixedTravel.calls
    [plan] = await _talk(st, deps, "Yes")
    assert isinstance(plan, PlanEvent) and plan.plan.items[0].site.site_id == "bus"
    assert plan.plan.items[0].travel["transit_min"] == 55 and plan.plan.items[0].travel["level"] == 2
    assert plan.plan.items[0].options == []      # "far" is beyond the agreed level: not offered either
    assert FixedTravel.calls == calls and st.travel_level == 2          # times were not looked up again


async def test_saying_no_keeps_the_search_where_it_was():
    deps, st = _deps(), SessionState.new("u" * 32)
    await _talk(st, deps, "I need food", "walk in, any day", "no preference")
    [plan] = await _talk(st, deps, "no")
    item = plan.plan.items[0]
    assert item.site is None and "within 40 minutes on foot or by public transit" in item.note and not plan.plan.complete
    # why: the filters one at a time, then the distance agreed; and what going farther would find
    steps = [(x["label"], x["count"]) for x in item.trace["steps"]]
    assert steps[0][1] == 2 and steps[-1] == ("within 40 minutes on foot or by public transit", 0)
    assert any(r["field"] == "travel" and "Bus Pantry" in r["label"] for r in item.trace["relax"])
    assert plan.plan.farther == T.LEVEL_TEXT[2]
    # the plan's offer to look farther: a "yes" now goes on from there, no new search
    [plan] = await _talk(st, deps, "yes")
    assert isinstance(plan, PlanEvent) and plan.plan.items[0].site.site_id == "bus" and st.travel_level == 2


def _far_deps():
    """Only a pantry in another, distant county (Indianapolis): outside the area searched from South Bend."""
    sites = MemorySites([Site("indy", "Indy Pantry", ("Food Assistance",), ("MARION",), "Indianapolis", "46204", intake_methods=("walk_in",),
                              lat=39.77, lon=-86.16, geo_precision="site")], "t")
    deps = make_deps(sites)
    deps.travel = FixedTravel()
    return deps


async def test_nothing_in_the_area_offers_all_of_indiana():
    deps, st = _far_deps(), SessionState.new("v" * 32)
    *_, ask = await _talk(st, deps, "I need food", "walk in, any day", "no preference")
    while isinstance(ask, QuestionEvent) and not ask.qid.startswith("travel"):   # a repair question first: change nothing
        [ask] = await _talk(st, deps, "no, I can't change that")
    assert isinstance(ask, QuestionEvent) and ask.qid == f"travel:{T.STATE_LEVEL}" and "anywhere in Indiana" in ask.text
    [plan] = await _talk(st, deps, "yes")
    assert isinstance(plan, PlanEvent) and plan.plan.items[0].site.site_id == "indy"
    assert plan.plan.items[0].travel["level"] == T.STATE_LEVEL and st.origin_wide


def test_an_unusable_credentials_secret_means_estimates_not_a_crash(tmp_path):
    from foodpath.adapters.otp import EstimatedTravel
    bad = tmp_path / "otp.json"
    bad.write_text("placeholder-not-json")
    assert isinstance(OtpTravel.from_env({"OTP_URL": "https://otp", "OTP_CREDENTIALS_FILE": str(bad)}), EstimatedTravel)
    good = tmp_path / "ok.json"
    good.write_text('{"headers": {"CF-Access-Client-Id": "a", "CF-Access-Client-Secret": "b"}}')
    assert isinstance(OtpTravel.from_env({"OTP_URL": "https://otp", "OTP_CREDENTIALS_FILE": str(good)}), OtpTravel)


def test_long_trips_read_in_hours():
    assert T.trip_text(T.Trip(walk_min=209)) == "3 h 29 min on foot"
    assert T.trip_text(T.Trip(walk_min=60)) == "1 hour on foot" and T.duration(45) == "45 minutes"


async def test_a_long_walk_gets_a_bus_time_from_a_later_day_or_an_estimate():
    """"walk in" is how to apply, not how to get there: a walk over 30 minutes is always shown with a bus time."""
    import json

    def otp(bus_on: set[str]):
        def handler(req):
            v = json.loads(req.content)["variables"]
            if [m["mode"] for m in v["modes"]] == ["WALK"]:
                return httpx.Response(200, json={"data": {"plan": {"itineraries": [
                    {"duration": 3540, "legs": [{"mode": "WALK", "duration": 3540, "transitLeg": False, "route": None}]}]}}})
            its = [{"duration": 1320, "legs": [{"mode": "BUS", "duration": 1320, "transitLeg": True, "route": {"shortName": "4"}}]}] \
                if v["date"] in bus_on else []
            return httpx.Response(200, json={"data": {"plan": {"itineraries": its}}})
        return OtpTravel("http://otp", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    sunday = dt.datetime(2026, 11, 8, 10, 0, tzinfo=T.TZ)
    [trip] = await otp({"2026-11-09"}).trips((41.69, -86.28), [(41.67, -86.25)], sunday)
    assert (trip.walk_min, trip.transit_min, trip.transit_day, trip.routes) == (59, 22, "Monday", ["4"])
    assert not trip.by_transit and T.level_of(trip, True) == 2          # no bus on Sunday: the walk (59) decides the level
    assert "no bus that day, 22 minutes by public transit on Monday, Route 4" in T.trip_text(trip)
    [none] = await otp(set()).trips((41.69, -86.28), [(41.67, -86.25)], sunday)
    assert none.transit_estimated and none.transit_min and not none.transit_day
    assert "no bus route found" in T.trip_text(none) and "(estimated)" in T.trip_text(none)


async def test_how_the_person_travels_is_asked_once_before_the_first_search():
    deps, st = _deps(), SessionState.new("m" * 32)
    origin = Gazetteer.default().from_phone(41.6762, -86.2520).to_dict()
    talk = lambda text, **kw: _final(handle_turn(st, text, deps, EngineConfig(), origin=origin, **kw))   # noqa: E731
    await talk("I need food")
    ask = await talk("walk in, any day")             # "walk in" is how the place takes people in, not how they travel
    if ask.qid != "travel_mode":
        ask = await talk("no preference")
    assert ask.qid == "travel_mode" and ask.text.startswith("How will you get to the food site?")
    assert [o["id"] for o in ask.options] == ["walk", "bike", "transit", "drive", "unsure"]
    cook = await talk("I'll drive")
    assert cook.qid == "cooking" and st.travel_modes == ["drive"]          # then whether they can cook, also no model
    assert [o["id"] for o in cook.options] == ["cook", "heat", "none"]
    plan = await talk("Yes, I can cook")
    assert isinstance(plan, PlanEvent) and st.cooking == "cook"
    item = plan.plan.items[0]
    assert item.site.site_id == "bus" and item.travel["modes"] == ["drive"] and item.travel["drive_min"] == 10
    assert item.travel["level"] == 1 and item.options == []      # 40 minutes by car first: "far" (50) waits for a yes
    assert not any(m["content"] == "I'll drive" for m in st.messages if m.get("kind") != "mode")   # not search evidence


async def test_saved_answers_get_one_check_instead_of_the_questions_and_intake_is_never_asked():
    deps, st = _deps(), SessionState.new("n" * 32)
    origin = Gazetteer.default().from_phone(41.6762, -86.2520).to_dict()
    saved = dict(travel_modes=("transit",), profile_documents=("photo_id",), profile_eligibility=("senior",), cooking="none")
    talk = lambda text: _final(handle_turn(st, text, deps, EngineConfig(), origin=origin, **saved))   # noqa: E731
    check = await talk("I need food")
    assert check.qid == "saved" and [o["id"] for o in check.options] == ["saved_yes", "saved_change"]
    assert "Photo ID" in check.text and "Senior (60+)" in check.text and "Bus or train" in check.text and "can't cook" in check.text
    seen = [await talk("Yes, still right")]
    while not isinstance(seen[-1], PlanEvent) and len(seen) < 5:
        seen.append(await talk("yes" if seen[-1].qid.startswith("travel:") else "any day"))
    assert isinstance(seen[-1], PlanEvent) and st.travel_modes == ["transit"] and st.cooking == "none"
    asked = [f for e in seen if isinstance(e, QuestionEvent) for f in e.fields]
    assert not set(asked) & {"travel_mode", "cooking", "available_documents", "eligibility", "intake_methods"}
    # "Change": asked again, from scratch
    st2 = SessionState.new("o" * 32)
    talk2 = lambda text: _final(handle_turn(st2, text, deps, EngineConfig(), origin=origin, **saved))   # noqa: E731
    await talk2("I need food")
    asked, ev = [], await talk2("Change")
    while isinstance(ev, QuestionEvent) and len(asked) < 6:
        asked += ev.fields
        ev = await talk2("Driving or a ride" if ev.qid == "travel_mode" else "No, I can't cook or heat" if ev.qid == "cooking"
                         else "Photo ID; None of these" if ev.multi else "any day")
    assert {"travel_mode", "cooking"} <= set(asked) and st2.travel_modes == ["drive"] and st2.cooking == "none"


async def test_documents_and_situation_are_chips_read_exactly_and_editable():
    deps, st = _deps(), SessionState.new("c" * 32)
    origin = Gazetteer.default().from_phone(41.6762, -86.2520).to_dict()
    st.travel_modes, st.cooking = ["walk"], "cook"
    talk = lambda text, **kw: _final(handle_turn(st, text, deps, EngineConfig(), origin=origin, **kw))   # noqa: E731
    ask = await talk("I need food, any day")
    while not (isinstance(ask, QuestionEvent) and ask.multi) and not isinstance(ask, PlanEvent):
        ask = await talk("no preference")
    assert ask.multi and {o["group"] for o in ask.options} == {"documents", "situation"}
    await talk("Photo ID, Proof of address (utility bill or lease); Senior (60+)")
    need = st.joint["candidates"][0]["artifact"]["needs"][0]
    assert need["available_documents"] == ["photo_id", "proof_of_address"] and need["eligibility"] == ["senior"]
    number = [m for m in st.messages if m["role"] == "person"].index(next(m for m in st.messages if m.get("picks"))) + 1
    await talk("No documents; Pregnant", edit_index=number)                    # changed with the pencil
    need = st.joint["candidates"][0]["artifact"]["needs"][0]
    assert need["available_documents"] == "none" and need["eligibility"] == ["pregnant"]
    from foodpath.core.engine import wording as W
    ids = [o["id"] for o in ask.options if o["group"] == "situation"]
    assert ids[:3] == ["senior", "pregnant", "family"] and ids[-1] == "none_situation" and "veteran" not in ids
    limited = [Site(f"s{i}", "Meals", ("Food Assistance",), ("ST. JOSEPH" if i % 2 else "MARION",), eligibility=("low_income",))
               for i in range(W.EXTRA_MIN)]
    assert W.situation_extra(limited) == ["low_income"] and W.situation_extra(limited[1:]) == []   # counted over all the data


async def test_someone_who_cannot_cook_gets_hot_meals_first_and_a_no_kitchen_guide():
    sites = MemorySites([Site("pantry", "Near Food Pantry", ("Food Assistance",), ("ST. JOSEPH",), "South Bend", "46617",
                              intake_methods=("walk_in",), lat=41.6765, lon=-86.2525, geo_precision="site"),
                         Site("meal", "Community Soup Kitchen", ("Food Assistance",), ("ST. JOSEPH",), "South Bend", "46617",
                              intake_methods=("walk_in",), lat=41.680, lon=-86.250, geo_precision="site")], "t")
    deps = make_deps(sites)
    deps.travel = None                   # times estimated from distance: both a few minutes' walk
    for cooking, first in (("cook", "pantry"), ("none", "meal")):
        st = SessionState.new(cooking[0] * 32)
        st.travel_modes, st.cooking = ["walk"], cooking
        [plan] = await _talk(st, deps, "I need food, any day, no documents, none of these apply")
        while not isinstance(plan, PlanEvent):
            [plan] = await _talk(st, deps, "no preference")
        item = plan.plan.items[0]
        assert item.site.site_id == first and [o["site"]["site_id"] for o in item.options] == [x for x in ("pantry", "meal") if x != first]
    from foodpath.core import cooking as CK
    assert CK.living_flags("heat") == ["no_kitchen"] and CK.living_flags("cook") == []


def test_reading_how_someone_travels():
    assert T.read_modes("walking or the bus") == ("walk", "transit") and T.read_modes("my friend gives me a ride") == ("drive",)
    assert T.read_modes("I don't have a car, I take the bus") == ("transit",) and T.read_modes("not sure") == ()
    assert T.read_modes("walk in") is None and T.read_modes("tuesday") is None
    trip = T.Trip(walk_min=60, transit_min=25, bike_min=20, drive_min=9)
    assert T.level_of(trip, True, modes=("walk",)) == 2 and T.level_of(trip, True, modes=("drive",)) == 1
    assert T.trip_text(trip, ("drive",)) == "9 minutes by car" and T.trip_text(trip, ("walk", "bike")) == "20 minutes by bike"
    assert T.level_text(2, ("bike",)) == "an hour by bike" and T.level_text(2) == T.LEVEL_TEXT[2]


async def _final(events):
    return next(e for e in [e async for e in events] if not isinstance(e, (StatusEvent, StateEvent)))


async def test_several_ways_can_be_picked_and_the_answer_edited_later():
    deps, st = _deps(), SessionState.new("e" * 32)
    origin = Gazetteer.default().from_phone(41.6762, -86.2520).to_dict()
    talk = lambda text, **kw: _final(handle_turn(st, text, deps, EngineConfig(), origin=origin, **kw))   # noqa: E731
    ask = await talk("I need food, any day, no preference")
    while ask.qid != "travel_mode":
        ask = await talk("no preference")
    assert ask.multi
    await talk("Walking, Bus or train")                           # the tapped buttons, sent together
    assert st.travel_modes == ["walk", "transit"]
    await talk("Yes, I can cook")
    assert st.cooking == "cook"
    number = [m for m in st.messages if m["role"] == "person"].index(
        next(m for m in st.messages if m.get("kind") == "mode" and m["role"] == "person")) + 1
    plan = await talk("Driving or a ride", edit_index=number)     # changed with the pencil, like any other answer
    assert isinstance(plan, PlanEvent) and st.travel_modes == ["drive"] and plan.plan.items[0].travel["modes"] == ["drive"]
    assert T.read_modes("A pie, Autobús o tren") == ("walk", "transit") and T.read_modes("En auto o alguien me lleva") == ("drive",)


def test_proof_of_address_stands_for_a_utility_bill_or_lease():
    from foodpath.core.engine.vocab import canon_documents, with_address_proofs
    assert set(with_address_proofs(["proof_of_address"])) == {"proof_of_address", "utility_bill", "lease"}
    assert set(with_address_proofs(["lease", "photo_id"])) == {"lease", "photo_id", "proof_of_address", "utility_bill"}
    assert with_address_proofs(["photo_id"]) == ["photo_id"]
    assert canon_documents(["utility_bill", "lease", "photo_id"]) == ["proof_of_address", "photo_id"]
