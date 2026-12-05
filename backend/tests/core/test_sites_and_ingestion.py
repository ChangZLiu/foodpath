"""Site search semantics (ported from HoosierHelp) and the ingestion converter."""
import json

import pytest

from foodpath.adapters.sites_memory import MemorySites
from foodpath.core.models import SearchProgram, Site
from foodpath.ingestion.convert import convert
from tests.conftest import ROOT

FOOD = ("Food Assistance",)


def ids(sites, **kw):
    return [s.site_id for s in sites.search(SearchProgram(service_categories=FOOD, **kw), limit=20)]


def test_category_is_a_hard_filter(sites):
    assert "demo-006" not in ids(sites)


def test_location_is_or_across_counties_cities_and_zips(sites):
    assert set(ids(sites, counties=("MAPLE",))) == {"demo-001", "demo-002"}
    assert set(ids(sites, counties=("MAPLE",), zipcodes=("99010",))) == {"demo-001", "demo-002", "demo-003", "demo-004"}
    assert ids(sites, cities=("brookfield",)) == ids(sites, cities=("BROOKFIELD",))


def test_schedule_day_time_and_window(sites):
    assert "demo-001" in ids(sites, schedule={"day": "fri", "time": "11:00"})
    assert "demo-001" not in ids(sites, schedule={"day": "fri", "time": "13:00"})
    assert "demo-003" in ids(sites, schedule={"day": "tue", "start_time": "15:00", "end_time": "18:00"})
    # a window is when the person can go: open 14:00-19:00 fits 13:00-18:00 (4 hours inside it), not 10:00-14:20 (20 min)
    assert "demo-003" in ids(sites, schedule={"day": "tue", "start_time": "13:00", "end_time": "18:00"})
    assert "demo-003" not in ids(sites, schedule={"day": "tue", "start_time": "10:00", "end_time": "14:20"})
    assert "demo-003" not in ids(sites, schedule={"day": "tue", "start_time": "19:00", "end_time": "21:00"})


def test_24_hour_requirement():
    s = MemorySites([Site("a", "A", ("Housing and Shelter",), windows=tuple((d, 0, 1440) for d in ("mon", "tue"))),
                     Site("b", "B", ("Housing and Shelter",), windows=(("mon", 480, 1020),))], "t")
    assert [x.site_id for x in s.search(SearchProgram(("Housing and Shelter",), schedule={"requires_24_hours": True}))] == ["a"]


def test_documents_must_cover_requirements(sites):
    assert "demo-005" not in ids(sites, available_documents=("photo_id",))
    assert "demo-005" in ids(sites, available_documents=("photo_id", "proof_of_income"), eligibility=("low_income", "disability"))
    # a site serves any one of its groups (was: all tags required, the benchmark's rule; real 211 groups such as
    # "family, low income, senior" are alternatives)
    assert "demo-005" in ids(sites, available_documents=("photo_id", "proof_of_income"), eligibility=("low_income",))
    assert "demo-005" not in ids(sites, available_documents=("photo_id", "proof_of_income"), eligibility=("senior",))


def test_ordering_is_score_then_name(sites):
    got = sites.search(SearchProgram(FOOD, counties=("RIVER",), intake_methods=("walk_in",)))
    assert [s.name for s in got] == sorted(s.name for s in got)


CSV = """resource_id,service_name,service_categories,counties,city,zipcode,schedule_windows,intake_methods,document_requirements,eligibility
a,Good Pantry,Food Assistance,Lake County,Gary,46401,"[{""day"":""mon"",""start"":""09:00"",""end"":""17:00""}]",walk_in,none,none
b,Bad Category,Groceries,LAKE,Gary,46401,,walk_in,none,none
c,Bad Window,Food Assistance,LAKE,Gary,46401,"[{""day"":""mon"",""start"":""17:00"",""end"":""09:00""}]",walk_in,none,none
a,Duplicate,Food Assistance,LAKE,Gary,46401,,walk_in,none,none
"""


def test_converter_normalizes_and_rejects():
    doc, manifest = convert(CSV, "v1", "test")
    assert manifest["accepted"] == 1 and manifest["rejected"] == 3 and not manifest["ok"]   # 75% rejected: pointer must not move
    site = Site.from_dict(doc["sites"][0])
    assert site.counties == ("LAKE",) and site.windows == (("mon", 540, 1020),)
    assert {r["error"].split()[0] for r in manifest["rejects"]} == {"unknown", "bad", "duplicate"}
    json.dumps(doc)


def test_coordinates_and_their_precision_are_read_and_checked():
    head = "resource_id,service_name,service_categories,counties,city,zipcode,schedule_windows,intake_methods,document_requirements,eligibility,address,phone,lat,lon,geo_precision\n"
    ok = "in211-1-2-pantry,Food Pantry,Food Assistance,ST. JOSEPH,South Bend,46613,,walk_in,,,1412 Carroll Street,574-234-3111,41.659826,-86.245894,site\n"
    doc, man = convert(head + ok + ok.replace("in211-1-2", "in211-1-3").replace(",site", ",guess")
                       + ok.replace("in211-1-2", "in211-1-4").replace("41.659826,-86.245894,site", ",,zip"), "v", "t")
    s = doc["sites"][0]
    assert (s["lat"], s["lon"], s["geo_precision"], s["address"]) == (41.659826, -86.245894, "site", "1412 Carroll Street")
    assert [r["error"] for r in man["rejects"]] == ["bad geo_precision 'guess'", "bad geo_precision 'zip'"]   # zip needs a point


def test_enrichment_keeps_checked_211_points_and_falls_back_to_the_zip_centre(tmp_path):
    import csv
    import importlib.util
    spec = importlib.util.spec_from_file_location("enrich", ROOT / "scripts" / "enrich_sites.py")
    enrich = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(enrich)
    tagged, full, out = tmp_path / "t.csv", tmp_path / "f.csv", tmp_path / "o.csv"
    tagged.write_text("resource_id,service_name,service_categories,counties,city,zipcode\n"
                      "in211-1-2-food-pantry,Food Pantry,Food Assistance,ST. JOSEPH,South Bend,46613\n"
                      "in211-1-3-shelter,Shelter,Housing,ST. JOSEPH,South Bend,46613\n"
                      "in211-1-4-far,Far,Housing,ST. JOSEPH,South Bend,46613\n")
    full.write_text("agency_id,site_id,service_name,address_1,address_2,site_number,latitude,longitude\n"
                    "1,2,Food Pantry,1412 Carroll Street,,574-234-3111,41.659826,-86.245894\n"
                    "1,3,Shelter,Confidential,,,0,0\n"
                    "1,4,Far,1 Main St,,,39.77,-86.16\n")       # Indianapolis: not near 46613
    assert enrich.main([str(tagged), str(full), str(out)]) == 0
    rows = {r["resource_id"]: r for r in csv.DictReader(open(out))}
    assert rows["in211-1-2-food-pantry"]["geo_precision"] == "site" and rows["in211-1-2-food-pantry"]["phone"] == "574-234-3111"
    assert rows["in211-1-3-shelter"]["geo_precision"] == "zip" and rows["in211-1-3-shelter"]["address"] == ""
    assert rows["in211-1-4-far"]["geo_precision"] == "zip"


# ----- researched detail: monthly and one-off schedules, extra fields, research ingestion -----
import datetime as dt  # noqa: E402
from pathlib import Path  # noqa: E402

from foodpath.ingestion import research  # noqa: E402

NOV_9 = dt.date(2026, 11, 9)          # a Monday; Tuesdays that month: 3 (1st), 10 (2nd), 17, 24 (4th, last)


def _sb(**kw):
    return MemorySites([Site(**{"site_id": "x", "name": "X", "categories": FOOD, **kw})], "t")


def _found(sites, today, **sch):
    return [s.site_id for s in sites.search(SearchProgram(FOOD, schedule=sch), today=today)]


def test_monthly_window_matches_only_its_weeks():
    s = _sb(monthly=(("tue", 840, 1020, (2, 3, 4), ()),))           # 2nd, 3rd and 4th Tuesday, 2-5 pm
    assert _found(s, NOV_9, day="tue") == ["x"]                     # next Tuesday is Nov 10, the 2nd
    assert _found(s, dt.date(2026, 11, 25), day="tue") == []        # next is Dec 1, a 1st Tuesday
    assert _found(s, NOV_9, day="tue", time="18:00") == []          # right week, closed at that hour
    assert _found(s, NOV_9, day="wed") == []
    assert _found(s, NOV_9) == ["x"]                                # any day: a monthly place can be visited


def test_monthly_last_week_and_months():
    last = _sb(monthly=(("tue", 600, 720, (-1,), ()),))
    assert _found(last, dt.date(2026, 11, 23), day="tue") == ["x"]  # Nov 24 is the last Tuesday
    assert _found(last, NOV_9, day="tue") == []
    paul = _sb(monthly=(("thu", 600, 720, (4,), tuple(range(1, 11))), ("thu", 600, 720, (3,), (11, 12))))
    assert _found(paul, dt.date(2026, 11, 16), day="thu") == ["x"]  # Nov 19: 3rd Thursday, the Nov-Dec rule
    assert _found(paul, dt.date(2026, 11, 23), day="thu") == []     # Nov 26: 4th Thursday, but not in November
    assert _found(paul, dt.date(2026, 10, 19), day="thu") == ["x"]  # Oct 22: 4th Thursday


def test_one_off_dates():
    s = _sb(dates=(("2026-11-11", 840, 930),))
    assert _found(s, NOV_9, day="wed") == ["x"]
    assert _found(s, NOV_9, day="wed", time="16:00") == []
    assert _found(s, NOV_9, day="thu") == []
    assert _found(s, NOV_9) == ["x"]                                 # still to come
    assert _found(s, dt.date(2026, 11, 12)) == []                    # over


def test_weekly_behaviour_unchanged_and_unclear_ranks_lower():
    s = MemorySites([Site("a", "A", FOOD, windows=(("mon", 540, 600),), status="unclear"),
                     Site("b", "B", FOOD, windows=(("mon", 540, 600),))], "t")
    assert _found(s, NOV_9, day="mon") == ["b", "a"]
    assert _found(s, NOV_9, day="tue") == []


def test_site_round_trip_keeps_researched_fields():
    site = Site("x", "X", FOOD, monthly=(("tue", 1, 2, (1, 3), (11,)),), dates=(("2026-11-11", 1, 2),), foods=("rice",),
                zip_limits=("46616",), rules=("Bring: photo ID",), sources=("https://example.org",), status="active")
    back = Site.from_dict(json.loads(json.dumps(site.to_dict())))
    assert back == site


def _research_dir(tmp_path: Path, recs, rules=None, seed=None) -> Path:
    (tmp_path / "work").mkdir()
    (tmp_path / "providers.json").write_text(json.dumps(recs))
    (tmp_path / "load_rules.json").write_text(json.dumps(rules or {}))
    (tmp_path / "work" / "in211_stjoseph_food.json").write_text(json.dumps(seed or []))
    return tmp_path


def _rec(**kw):
    return {"id": "sb-1", "provider_name": "Faith Baptist Church", "program_name": "Food Pantry (listed in 211 as X)",
            "service_type": "food_pantry", "address": "1002 N Blaine Ave", "city": "South Bend", "zip": "46616",
            "schedule": [{"day": "tue", "start": "14:00", "end": "17:00", "recurrence": w} for w in ("2nd", "3rd", "4th")],
            "eligibility": {"residency": "Residents of ZIP 46616", "zip_codes": ["46616"], "age": None, "income": None,
                            "other": "Open (per 211)"},
            "visit_limit": "Once per month", "documents_required": ["photo ID (per 211; first visit only)", "proof of address"],
            "intake": ["walk_in", "call_first", "delivery"], "foods_provided": ["canned goods"], "status": "active",
            "confidence": "high", "in211_match": "Faith Baptist Church + Food Pantry",
            "sources": [{"url": "https://example.org/pantry", "accessed": "2026-11-09"}], **kw}


def test_research_build_maps_vocab_and_replaces_211_rows(tmp_path):
    seed = [{"agency_id": "3520", "site_id": "7407", "agency_name": "Faith Baptist Church", "service_name": "Food Pantry"}]
    base = {"version": "b1", "sites": [Site("in211-3520-7407-food-pantry", "Food Pantry", FOOD).to_dict(),
                                       Site("in211-9-9-other", "Other", FOOD).to_dict()]}
    d = _research_dir(tmp_path, [_rec(), _rec(id="sb-2", status="closed", in211_match=None),
                                 _rec(id="sb-3", in211_match=None, address="Multiple sites")],
                      rules={"exclude": {}}, seed=seed)
    doc, manifest = research.build(d, base, "v-test")
    sites = {s["site_id"]: Site.from_dict(s) for s in doc["sites"]}
    faith = sites["in211-3520-7407-food-pantry"]                       # one-to-one match keeps the 211 id
    assert faith.name == "Faith Baptist Church – Food Pantry"
    assert faith.monthly == (("tue", 840, 1020, (2, 3, 4), ()),) and faith.windows == ()
    assert faith.intake_methods == ("call", "walk_in")
    assert faith.document_requirements == ("photo_id", "proof_of_address")
    assert faith.zip_limits == ("46616",) and faith.status == "active" and faith.foods == ("canned goods",)
    assert faith.rules == ("Residents of ZIP 46616", "Delivers food to your home", "Bring: photo ID (first visit only); proof of address")
    assert faith.geo_precision == "zip" and faith.lat is not None    # no geocode cache: the ZIP centre
    assert "in211-9-9-other" in sites                                  # rows not researched are kept
    assert [r["id"] for r in manifest["rejects"]] == ["sb-2", "sb-3"]  # closed, and no street address
    assert manifest["replaced_211_rows"] == ["in211-3520-7407-food-pantry"]


def test_research_exclude_and_patch(tmp_path):
    d = _research_dir(tmp_path, [_rec(in211_match=None), _rec(id="sb-2", in211_match=None, address="", zip=None)],
                      rules={"exclude": {"sb-1": "ended"}, "patch": {"sb-2": {"address": "615 N. Michigan St.", "zip": "46601",
                                                                              "reason": "test"}}})
    doc, manifest = research.build(d, {"version": "b", "sites": []}, "v")
    assert [s["site_id"] for s in doc["sites"]] == ["sb-2"] and doc["sites"][0]["address"] == "615 N. Michigan St."
    assert manifest["excluded"] == [{"id": "sb-1", "reason": "ended"}]


def test_built_south_bend_file_loads_and_finds_wednesday_pantries():
    path = ROOT / "data" / "in211-sb-20261109-geo.json.gz"
    if not path.exists():               # Indiana 211 data is not distributed with the code
        pytest.skip("needs the Indiana 211 South Bend snapshot")
    sites = MemorySites.from_file(path)
    found = [s.name for s in sites.search(SearchProgram(FOOD, schedule={"day": "wed", "time": "11:00"}, cities=("South Bend",)),
                                          limit=20, today=NOV_9)]
    assert any(n.startswith("Catholic Charities") for n in found)


def test_a_place_already_closed_today_is_not_offered():
    import datetime as dt
    from foodpath.core.travel import TZ
    morning = Site("am", "Morning Pantry", ("Food Assistance",), ("ST. JOSEPH",), "South Bend", "46617", windows=(("tue", 540, 660),))
    later = Site("pm", "Afternoon Pantry", ("Food Assistance",), ("ST. JOSEPH",), "South Bend", "46617", windows=(("tue", 780, 900),))
    repo = MemorySites([morning, later], "t")
    today = SearchProgram.from_args({"service_categories": ["Food Assistance"], "schedule": {"day": "tue"}})
    ids = lambda **kw: [s.site_id for s in repo.search(today, **kw)]   # noqa: E731
    tue_2pm = dt.datetime(2026, 11, 10, 14, 0, tzinfo=TZ)              # a Tuesday, South Bend time
    assert ids(now=tue_2pm) == ["pm"]                                  # 9-11 am is over; 1-3 pm is still open
    assert ids(now=tue_2pm.replace(hour=16)) == []                     # both over
    assert sorted(ids(now=tue_2pm.replace(hour=8))) == ["am", "pm"]     # the morning: both later today
    assert sorted(ids(now=tue_2pm - dt.timedelta(days=1))) == ["am", "pm"]   # asked on Monday for Tuesday: both
    at_10 = SearchProgram.from_args({"service_categories": ["Food Assistance"], "schedule": {"day": "tue", "time": "10:00"}})
    assert [s.site_id for s in repo.search(at_10, now=tue_2pm)] == ["am"]   # a time the person named is theirs to choose
    assert ids(now=dt.datetime(2026, 11, 10, 19, 0, tzinfo=dt.timezone.utc)) == ["pm"]   # 7 pm UTC is 2 pm in South Bend


def test_places_are_titled_by_their_site_and_service_and_keep_their_organization():
    from foodpath.ingestion.convert import convert_row, display_name
    assert display_name("Brothers' Keepers", "Food Pantry") == "Brothers' Keepers – Food Pantry"
    assert display_name("Emmaus Lutheran Church Food Pantry", "Food Pantry") == "Emmaus Lutheran Church Food Pantry"   # says it already
    assert display_name("", "Food Pantry") == "Food Pantry"                                    # an older file without names
    row = {"resource_id": "in211-5423-10674-food-pantry", "service_name": "Food Pantry", "service_categories": "Food Assistance",
           "counties": "LAKE", "city": "Gary", "zipcode": "46407", "site_name": "Brothers' Keepers", "agency_name": "Brothers' Keeper"}
    s = convert_row(row, "test")
    assert (s.name, s.provider, s.program) == ("Brothers' Keepers – Food Pantry", "Brothers' Keeper", "Food Pantry")
    plain = convert_row({k: v for k, v in row.items() if k not in ("site_name", "agency_name")}, "test")
    assert (plain.name, plain.provider, plain.program) == ("Food Pantry", "", "")
