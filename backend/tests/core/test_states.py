"""The state pipeline (ingestion/states): a 211 CSV in, joined and cross-checked with another source, then enriched."""
from __future__ import annotations

import json

from foodpath.ingestion.states import config as C
from foodpath.ingestion.states import join as J
from foodpath.ingestion.states.records import RawRecord, address_key, parse_hours, phone_key
from foodpath.ingestion.states.sources import csv211, wa211_pdf


def test_211_short_hours_become_windows():
    assert parse_hours("M-F, 9am-5pm.")[0] == [(d, 540, 1020) for d in ("mon", "tue", "wed", "thu", "fri")]
    assert parse_hours("T, Th, 10am-noon.")[0] == [("tue", 600, 720), ("thu", 600, 720)]
    assert parse_hours("T, 3:30-5pm.")[0] == [("tue", 930, 1020)]                       # the start takes the end's pm
    assert parse_hours("1st & 3rd Th, 1-2:30pm.")[1] == [("thu", 780, 870, (1, 3))]
    assert parse_hours("4th W of the month, 2pm-4pm; check for holiday hours")[1] == [("wed", 840, 960, (4,))]
    weekly, _ = parse_hours("Distribution: M Th, 9:30-11:30am; Tu, 5-6:30pm. Donations accepted: Tu W F, 9am-noon")
    assert weekly == [("mon", 570, 690), ("thu", 570, 690), ("tue", 1020, 1110)]        # donation hours are not food hours
    assert parse_hours("Call for an appointment") == ([], [])


def test_matching_keys_ignore_formatting():
    assert phone_key("(425) 392-4123 ext. 102") == phone_key("+1-425-392-4123") == "4253924123"
    assert address_key("605 Road 36", "99301") == address_key("605 Rd 36, Suite 2", "99301-1234")
    assert address_key("3423 East Carlisle Avenue", "99217") == address_key("3423 E Carlisle Ave", "99217")


def test_a_211_printout_record_is_read_with_wrapped_lines():
    block = """offered by St Vincent de Paul District
Council of Spokane at Mary Queen
Food Pantry
Phone (509) 844-1589
Hours M-F, 9am-5pm.
Website spokanesvdp.com
Address 3423 East Carlisle Avenue, Spokane,
WA 99217"""
    r = wa211_pdf.parse_record(block)
    assert (r.agency, r.site, r.program) == ("St Vincent de Paul District Council of Spokane", "Mary Queen", "Food Pantry")
    assert (r.address, r.city, r.state, r.zipcode) == ("3423 East Carlisle Avenue", "Spokane", "WA", "99217")


def test_any_211_csv_is_read_by_its_column_names(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("Organization Name,Service Name,Address 1,City,State,Postal Code,Phone Number,Hours of Operation,Notes\n"
                 "Hope Pantry,Food Pantry,1 Main St,Olympia,WA,98501,(360) 555-0100,\"W, 1-3pm.\",x\n"
                 "Second Place,Food Bank,\"2 Oak Ave, Tacoma, WA 98402\",,,,,,\n"
                 ",,,,,,,,\n")
    recs, rep = csv211.read(p, "WA")
    assert [(r.agency, r.city, r.zipcode) for r in recs] == [("Hope Pantry", "Olympia", "98501"), ("Second Place", "Tacoma", "98402")]
    assert recs[0].hours_text == "W, 1-3pm." and rep["columns_unused"] == ["Notes"] and len(rep["rejected"]) == 1
    out = tmp_path / "std.csv"
    csv211.write(recs, out)                                             # the standard format reads back the same
    again, _ = csv211.read(out, "WA")
    assert [r.to_dict() for r in again] == [r.to_dict() for r in recs]


def test_any_state_code_is_a_state():
    wa, tx = C.get("wa"), C.get("TX")
    assert (wa.name, wa.tz, wa.version_prefix) == ("Washington", "America/Los_Angeles", "wa211")
    assert wa.food_banks and tx.name == "Texas" and tx.food_banks == ()


def _rec(source, sid, **kw):
    return RawRecord(source=source, source_id=sid, state="WA", **kw)


def test_join_matches_cross_checks_and_keeps_only_the_state(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "BACKEND", tmp_path)
    cfg = C.get("WA")
    geo = lambda lat, lon, st="WA", county="Thurston": {"lat": lat, "lon": lon, "state": st, "zip": "", "county": county, "precision": "address"}  # noqa: E731
    cache = {"a|1 Main St, Olympia, WA 98501": geo(47.0, -122.9), "a|9 Elm St, Olympia, WA 98501": geo(47.01, -122.91),
             "a|5 River Rd, Portland, WA 97201": geo(45.5, -122.6, "OR", "Multnomah"),
             "p|47.000300,-122.900200": {**geo(47.0003, -122.9002), "precision": "site"},
             "p|47.300000,-122.500000": {**geo(47.3, -122.5, county="Pierce"), "precision": "site"}}
    (cfg.research_dir / "raw").mkdir(parents=True)
    (cfg.research_dir / "raw" / "geocode_cache.json").write_text(json.dumps(cache))
    raw = {"211": [_rec("211", "hope", agency="Hope Church", program="Food Pantry", address="1 Main St", city="Olympia",
                        zipcode="98501", phone="(360) 555-0100", hours_text="W, 1-3pm."),
                   _rec("211", "elm", agency="Elm Food Bank", program="Food Bank", address="9 Elm St", city="Olympia",
                        zipcode="98501", phone="(360) 555-0199"),
                   _rec("211", "river", agency="River Pantry", program="Food Pantry", address="5 River Rd", city="Portland",
                        zipcode="97201")],
           "osm": [_rec("osm", "node/1", agency="Hope Church Pantry", program="Hope Church Pantry", lat=47.0003, lon=-122.9002,
                        phone="+1 360 555 0101"),
                   _rec("osm", "node/2", agency="Blessing Box", program="Blessing Box", lat=47.3, lon=-122.5)]}
    doc, rep = J.join(cfg, raw, online=False)
    sites = {s["site_id"]: s for s in doc["sites"]}
    hope = sites["wa211-hope"]
    assert hope["source"] == "Washington 211; OpenStreetMap" and [list(w) for w in hope["windows"]] == [["wed", 780, 900]]
    assert list(hope["counties"]) == ["THURSTON"] and hope["state"] == "WA"
    assert rep["matches"][0]["by"] == "near" and rep["conflicts"][0]["field"] == "phone"     # same place, another number
    assert [o["state"] for o in rep["out_of_state"]] == ["OR"] and "wa211-river" not in sites
    box = sites["wa211-osm-node-2"]
    assert box["status"] == "unclear" and box["confidence"] == "low" and box["source"] == "OpenStreetMap (unconfirmed)"
    assert rep["confirmed_by_two_sources"] == 1 and rep["sites"] == 3
