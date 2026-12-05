"""The starting point: offline gazetteer, geocoder adapter (HTTP mocked), and a turn centred on the person's place."""
import httpx

from foodpath.adapters.geocode import Geocoder
from foodpath.adapters.sites_memory import MemorySites
from foodpath.core.config import EngineConfig
from foodpath.core.geo import Gazetteer, Origin, miles
from foodpath.core.models import PlanEvent, QuestionEvent, SessionState, Site, StateEvent, StatusEvent
from foodpath.core.turn import handle_turn
from tests.conftest import make_deps

GAZ = Gazetteer.default()
NOTRE_DAME = (41.6984, -86.2339)


def test_phone_coordinates_give_a_zip_code_and_a_nearby_search_area():
    o = GAZ.from_phone(*NOTRE_DAME)
    assert o.zipcode == "46556" and o.county == "ST. JOSEPH" and o.precision == "gps"
    assert "ST. JOSEPH" in o.counties and "ELKHART" in o.counties and "LAKE" not in o.counties
    assert o.map_query == "41.698400,-86.233900"
    assert GAZ.from_phone(41.88, -87.63) is None                     # Chicago is not in Indiana


def test_a_zip_code_town_or_county_is_read_without_a_service():
    assert GAZ.from_text("46617").label == "ZIP 46617, Indiana"
    assert GAZ.from_text("south bend indiana").label == "South Bend, IN"
    assert GAZ.from_text("South Bend, IN 46601").zipcode == "46601"
    assert GAZ.from_text("Saint Joseph County").precision == "county"
    assert GAZ.from_text("over by the big oak tree") is None


def test_every_site_place_is_found_and_distance_is_in_miles():
    site = Site("s", "Pantry", ("Food Assistance",), ("ELKHART",), "Elkhart", "46516")
    assert 10 < miles(NOTRE_DAME, GAZ.site_point(site)) < 20
    assert GAZ.site_point(Site("t", "T", (), ("ST. JOSEPH",), "Nowhere", "00000")) == GAZ.counties["ST. JOSEPH"]


def _geocoder(handler) -> Geocoder:
    return Geocoder(GAZ, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_a_street_address_is_geocoded_and_must_be_in_indiana():
    def census(req):
        assert "census.gov" in req.url.host and req.url.params["address"].endswith(", IN")
        return httpx.Response(200, json={"result": {"addressMatches": [{"matchedAddress": "227 W JEFFERSON BLVD, SOUTH BEND, IN, 46601",
                              "coordinates": {"x": -86.253, "y": 41.675}, "addressComponents": {"state": "IN"}}]}})
    o = await _geocoder(census).resolve("227 W Jefferson Blvd, South Bend")
    assert o.precision == "address" and o.label == "227 W Jefferson Blvd, South Bend, IN 46601" and o.zipcode == "46601"

    def elsewhere(req):
        if "census" in req.url.host:
            return httpx.Response(200, json={"result": {"addressMatches": []}})
        return httpx.Response(200, json=[{"lat": "41.88", "lon": "-87.63", "address": {"state": "Illinois"}}])
    assert await _geocoder(elsewhere).resolve("100 Main St, Chicago") is None


async def test_an_unknown_street_falls_back_to_its_zip_code_and_a_failing_service_is_skipped():
    def down(req):
        raise httpx.ConnectError("down")
    o = await _geocoder(down).resolve("123 Fakestreet Rd, Notre Dame, IN 46556")
    assert o.precision == "zip" and o.zipcode == "46556"
    assert await _geocoder(down).resolve("somewhere nice") is None


def _indiana_sites():
    return MemorySites([Site("far", "Elkhart Pantry", ("Food Assistance",), ("ELKHART",), "Elkhart", "46516", intake_methods=("walk_in",)),
                        Site("near", "Notre Dame Pantry", ("Food Assistance",), ("ST. JOSEPH",), "Notre Dame", "46556", intake_methods=("walk_in",)),
                        Site("gary", "Gary Pantry", ("Food Assistance",), ("LAKE",), "Gary", "46402", intake_methods=("walk_in",))], "t1")


async def test_with_a_starting_point_the_nearest_place_is_chosen_and_where_is_never_asked():
    deps = make_deps(_indiana_sites())
    origin = GAZ.from_phone(*NOTRE_DAME).to_dict()
    st = SessionState.new("g" * 32)
    finals = []
    st.travel_modes, st.cooking = ["walk"], "cook"            # answered: this test is about the place chosen
    for text in ("I need food", "walk in, any day", "no preference"):
        evs = [e async for e in handle_turn(st, text, deps, EngineConfig(), origin=origin)]
        final = next(e for e in evs if not isinstance(e, (StatusEvent, StateEvent)))
        finals.append(final)
        assert not (isinstance(final, QuestionEvent) and "location" in final.fields)
        if isinstance(final, PlanEvent):
            break
    plan = finals[-1].plan
    assert isinstance(finals[-1], PlanEvent) and plan.items[0].site.site_id == "near"
    assert plan.items[0].distance_miles is not None and plan.items[0].distance_miles < 2
    assert plan.items[0].program["counties"] and "LAKE" not in plan.items[0].program["counties"]
    assert plan.items[0].options == []       # Elkhart: over an hour away and outside the county, so never offered
    assert Origin.from_dict(st.origin).zipcode == "46556"


def test_a_post_office_zip_code_is_found_but_never_the_nearest_zip():
    o = GAZ.from_text("46660")                       # South Bend post office boxes: real, but no Census ZIP area
    assert o.zipcode == "46660" and o.county == "ST. JOSEPH" and o.precision == "zip" and "ST. JOSEPH" in o.counties
    assert GAZ.from_phone(*o.point).zipcode != "46660"
    assert GAZ.zip_in("PO Box 12, South Bend 46660") == "46660"


def test_a_zip_code_that_does_not_exist_is_named():
    assert GAZ.unknown_zip("46656") == "46656" and GAZ.unknown_zip("South Bend, IN 46656-1234") == "46656"
    assert GAZ.unknown_zip("46617") is None and GAZ.unknown_zip("46660") is None
    assert GAZ.unknown_zip("12345 Main St, South Bend") is None        # a house number is not a ZIP code
