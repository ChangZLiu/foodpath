"""Statewide pantry enrichment (ingestion/statewide): step 1 lists what each pantry lacks, the merge lays cited findings
over the same site records and keeps 211's values when a finding fails a check."""
from __future__ import annotations

import json

from foodpath.ingestion import statewide as SW


def site(sid, program="Food Pantry", county="MONROE", **kw):
    return {"site_id": sid, "name": f"Church – {program}", "program": program, "categories": ["Food Assistance"],
            "counties": [county], "city": "Bloomington", "zipcode": "47401", "address": "1 Main St",
            "windows": [["mon", 540, 1020]], "document_requirements": [], "rules": [], "foods": [], **kw}


SRC = [{"url": "https://church.example/pantry", "accessed": "2026-11-20", "source_date": None, "supports": "all"}]


def test_step_one_lists_pantries_and_what_each_lacks():
    base = {"version": "v1", "sites": [
        site("a"),                                                                          # 211 only: all three
        site("b", document_requirements=["photo_id"], foods=["canned beans"]),               # hours only (211's are rechecked)
        site("c", status="active", sources=["https://x"], hours_text="Tue 2-4"),             # researched hours
        site("d", program="Soup Kitchen"), site("e", program="Mobile Food Pantry Locator"),  # not pantries
        site("f", categories=["Housing and Shelter"]),
    ]}
    items, batches = SW.inventory(base, batch_size=8)
    assert {i["site_id"]: i["needs"] for i in items} == {
        "a": ["documents", "hours", "foods"], "b": ["hours"], "c": ["documents", "foods"]}
    assert items[0]["hours_on_file"] == ["mon 09:00-17:00"]
    assert [[i["site_id"] for i in b] for b in batches] == [["a", "b", "c"]]


def test_small_counties_share_a_batch_and_large_ones_split():
    base = {"sites": [site(f"m{i}", county="MARION") for i in range(5)] + [site("x", county="ADAMS"), site("y", county="BENTON")]}
    _, batches = SW.inventory(base, batch_size=3)
    assert [[i["county"] for i in b] for b in batches] == [["ADAMS", "BENTON"], ["MARION"] * 3, ["MARION"] * 2]


def finding(**kw):
    return {"site_id": "a", "status": "active", "confidence": "high", "sources": SRC, **kw}


def test_merge_lays_cited_findings_over_the_same_record(tmp_path):
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / "b001.json").write_text(json.dumps([
        finding(hours={"schedule": [{"day": "tue", "start": "14:00", "end": "16:00", "recurrence": "1st,3rd"}],
                       "schedule_text": "1st and 3rd Tuesday 2-4 pm", "source_url": SRC[0]["url"]},
                documents={"required": ["photo ID", "proof of address"], "none_required": False, "source_url": SRC[0]["url"]},
                foods={"items": ["peanut butter", "canned tuna"], "source": "donation_wishlist", "source_url": SRC[0]["url"]},
                website="https://church.example"),
        {"site_id": "b", "status": "closed", "sources": SRC},
    ]))
    base = {"version": "v1", "sites": [site("a"), site("b"), site("z")]}
    doc, manifest = SW.merge(tmp_path, base, "v2")
    a = next(s for s in doc["sites"] if s["site_id"] == "a")
    assert a["windows"] == [] and a["monthly"] == [["tue", 840, 960, [1, 3], []]]          # 211's office hours replaced
    assert a["document_requirements"] == ["photo_id", "proof_of_address"] and a["rules"] == ["Bring: photo ID; proof of address"]
    assert a["foods"] == ["peanut butter", "canned tuna"] and a["foods_source"] == "donations"
    assert a["status"] == "active" and a["sources"] == [SRC[0]["url"]] and a["address"] == "1 Main St"
    assert [s["site_id"] for s in doc["sites"]] == ["a", "z"]                               # closed left out, the rest kept
    assert manifest["applied"] == {"documents": 1, "hours": 1, "foods": 1} and manifest["ok"]


def test_a_part_without_its_source_is_not_applied(tmp_path):
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / "b001.json").write_text(json.dumps([
        finding(foods={"items": ["rice"], "source": "distributed", "source_url": "https://elsewhere.example"},
                documents={"required": [], "none_required": True, "source_url": SRC[0]["url"]}),
    ]))
    doc, manifest = SW.merge(tmp_path, {"sites": [site("a")]}, "v2")
    a = doc["sites"][0]
    assert a["foods"] == [] and a["rules"] == ["No documents needed"]
    assert manifest["rejects"] == [{"site_id": "a", "problems": ["foods: source_url is not in sources"]}]
    assert SW.have(a) == {"documents": True, "hours": False, "foods": False}


def test_a_quote_not_in_the_saved_page_drops_that_part(tmp_path):
    (tmp_path / "results").mkdir()
    page = tmp_path / "pages" / "a"
    page.mkdir(parents=True)
    (page / "01.txt").write_text(f"{SRC[0]['url']}\n\nFood pantry open Tuesdays 2 – 4 pm.\nBring a photo ID.")
    (page / "index.json").write_text(json.dumps({"pages": [{"url": SRC[0]["url"], "status": "ok", "file": "01.txt"}]}))
    (tmp_path / "results" / "b001.json").write_text(json.dumps([finding(
        read_from="pages",
        hours={"schedule": [{"day": "tue", "start": "14:00", "end": "16:00", "recurrence": "weekly"}],
               "schedule_text": "Tuesdays 2-4 pm", "quote": "open Tuesdays 2 - 4 PM", "source_url": SRC[0]["url"]},
        documents={"required": ["photo ID", "proof of income"], "quote": "Bring a photo ID and proof of income.",
                   "source_url": SRC[0]["url"]})]))
    doc, manifest = SW.merge(tmp_path, {"sites": [site("a")]}, "v2")
    a = doc["sites"][0]
    assert a["windows"] == [["tue", 840, 960]]                       # dash and case differences still match
    assert a["document_requirements"] == []                           # the quote is not on the page: dropped
    assert manifest["rejects"] == [{"site_id": "a", "problems": ["documents: quote not found in the saved page"]}]
    assert manifest["ok"]
