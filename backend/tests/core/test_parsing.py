"""Receiver/intake output parsing (ported from the research repo's tests/test_parsing.py, plus intake cases)."""
from foodpath.core.engine import intake as I
from foodpath.core.engine.receivers import RECEIVER_SCOPE, det_decision, make_receiver_canon, parse_receiver
from foodpath.core.engine.vocab import EMPTY, NONE, UNKNOWN

COUNTIES = ", ".join(f'"{c}"' for c in ["ADAMS", "ALLEN", "LAKE", "MARION", "ST. JOSEPH"] * 20)
TRUNCATED = ('<tool_call>\n{"name": "report_domain_decision", "arguments": {"decisions": [{"candidate": 1, "needs": [{"need_id": "need-1", '
             '"location": {"counties": [' + COUNTIES + '], "cities": [], "zipcodes": []}, "schedule": "none",')


def test_complete_call_parses():
    text = ('<tool_call>\n{"name": "report_domain_decision", "arguments": {"decisions": [{"candidate": 1, "needs": [{"need_id": "need-1", '
            '"location": {"counties": ["Lake County"]}}], "obligations": []}]}}\n</tool_call>')
    args = parse_receiver(text)
    assert args and args["decisions"][0]["candidate"] == 1
    _, norm = make_receiver_canon(RECEIVER_SCOPE["logistics"])(args)
    assert norm["decisions"]["1"]["needs"]["need-1"]["location"]["counties"] == ["LAKE COUNTY"]
    assert det_decision({"counties": ["Lake County"]}, "location", {"LAKE", "MARION"}) == {"counties": ["LAKE"]}


def test_truncated_call_is_salvaged():
    args = parse_receiver(TRUNCATED)
    assert args is not None, "token-limit truncation must not fail the invocation"
    _, norm = make_receiver_canon(RECEIVER_SCOPE["logistics"])(args)
    assert "1" in norm["decisions"]


def test_unknown_stays_unknown_and_is_an_obligation():
    text = '{"name": "report_domain_decision", "arguments": {"decisions": [{"candidate": 2, "needs": [{"need_id": "need-1", "schedule": "unknown"}], "obligations": []}]}}'
    _, norm = make_receiver_canon(RECEIVER_SCOPE["schedule"])(parse_receiver(text))
    assert norm["decisions"]["2"]["needs"]["need-1"]["schedule"] == UNKNOWN
    assert ["need-1", "schedule"] in norm["decisions"]["2"]["obligations"]


def test_think_blocks_and_fences_are_ignored():
    text = '<think>hmm {"x": 1}</think>```json\n{"name": "report_evidence_state", "arguments": {"needs": [{"service_categories": ["Food Assistance"]}], "sources": [1]}}\n```'
    obj = I.parse_intake(text)
    assert obj["needs"][0]["service_categories"] == ["Food Assistance"]


def test_field_normalization():
    assert I.norm_field("schedule", {"day": "Thursday", "time": "2"}) == {"day": "thu", "time": "14:00"}
    assert I.norm_field("intake_methods", []) == EMPTY
    assert I.norm_field("intake_methods", ["none"]) == NONE
    assert I.norm_field("intake_methods", ["call", "walk_in", "online", "email", "text", "mail"]) == NONE   # every method = no constraint
    assert I.norm_field("location", {"counties": ["marion county"]}) == {"counties": ["MARION COUNTY"]}
    assert I.norm_field("location", "somewhere") == UNKNOWN


def test_duplicate_needs_coalesce():
    _, norm = I.canon_intake({"needs": [{"service_categories": ["Food Assistance"]}, {"service_categories": ["Food Assistance"]}]})
    assert [n["need_id"] for n in norm["needs"]] == ["need-1"]
