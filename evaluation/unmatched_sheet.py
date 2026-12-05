"""Human check of the places the two best web-search baselines named that our directory does not have (GPT-5.5 and
Claude Opus 5.5, all facts at once + web search). One row per case: what the person needed, what the model said, the
phone it gave, the web pages its own searches returned for that place, and a travel estimate from ZIP centroids.

    PYTHONPATH=backend python -m evaluation.unmatched_sheet      # -> reports/unmatched-check.csv / .md
"""
from __future__ import annotations

import csv
import datetime as dt
import re
from collections import defaultdict

from evaluation.common import ROOT, read_jsonl, with_fixed
from evaluation.paper_numbers import Scorer

CONDITIONS = [("all-v2-qg-search-one", "bedrock:us.openai.gpt-5.5+search", "GPT-5.5"),
              ("all-full-213c", "bedrock:us.anthropic.claude-opus-5-5+search@once", "Claude Opus 5.5")]
NOT_IN = ("none", "address_other_name", "address_no_food_record")
WHY = {"none": "no place with this name or address nearby",
       "address_other_name": "the address is another organization's",
       "address_no_food_record": "the organization is there, but no food program in our data"}
STOP = {"the", "of", "and", "food", "pantry", "inc", "church", "center", "community", "a", "at", "in", "for"}


def words(s):
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in STOP and len(w) > 1}


def pages(name, address, results, raw):
    want, street = words(name), re.match(r"\s*(\d+\s+\w+)", address or "")
    scored = []
    for x in results:
        hay = f"{x.get('title', '')} {x.get('text', '')[:4000]}".lower()
        s = len(want & words(hay)) / max(1, len(want))
        if street and street.group(1).lower() in hay:
            s += 1
        if s >= 0.6:
            scored.append((s, x["url"]))
    seen, out = set(), []
    for u in re.findall(r"https?://[^\s)\]>\"']+", raw or "") + [u for _, u in sorted(scored, reverse=True)]:
        u = u.rstrip(".,;")
        if u not in seen:
            seen.add(u); out.append(u)
    return out[:3]


def main():
    from foodpath.core.geo import Gazetteer
    from foodpath.core.travel import estimate
    g = Gazetteer.default()
    persons = {p["persona_id"]: with_fixed(p) for p in read_jsonl(ROOT / "personas" / "v2-all.jsonl")}
    rows = []
    for run, system, label in CONDITIONS:
        s = Scorer(run)
        recs = {r["persona_id"]: r for r in s.recs if r["system"] == system}
        res = defaultdict(list)
        for x in read_jsonl(ROOT / "runs" / run / "llm_calls.jsonl"):
            if x.get("system") == system and x.get("purpose") == "tool:web_search":
                res[x["persona_id"]] += x.get("response") or []
        for pid, r in sorted(recs.items()):
            t = s.top.get((system, pid))
            if not t or t["match"]["method"] not in NOT_IN:
                continue
            p, place = persons[pid], next((q for q in r["places"] if q.get("rank") == 1), r["places"][0])
            day = dt.date.fromisoformat(p["when"]["date"])
            minutes = ""
            z = g.zip_in(place.get("address") or "")
            dest = g.zip_origin(z) if z else g.from_text(place.get("address") or "")
            if dest:
                o = g.zip_origin(p["origin"]["zip"])
                m = estimate((o.lat, o.lon), (dest.lat, dest.lon), tuple(p["travel"]["modes"])).minutes_for(tuple(p["travel"]["modes"]))
                minutes = "" if m is None else f"~{m:.0f} min ({dest.precision})"
            v = place.get("visit") or {}
            rows.append({
                "model": label, "case": pid, "case_kind": {"none": "infeasible"}.get(s.kind(pid), s.kind(pid)),
                "day": f"{day:%a %b} {day.day}", "need": p["need"]["category"],
                "person_has_documents": ", ".join(p["documents"]) or "none",
                "person_groups": ", ".join(p["eligibility"]) or "none",
                "travel": ", ".join(p["travel"]["modes"]) + f", max {p['travel']['max_minutes']} min",
                "from_zip": p["origin"]["zip"], "place": place.get("name", ""), "address": place.get("address") or "",
                "phone": place.get("phone") or "", "web": " ".join(pages(place.get("name"), place.get("address"), res[pid], r.get("raw_text"))),
                "model_said_hours": " ".join(x for x in (v.get("day"), v.get("start"), v.get("end")) if x),
                "model_said_bring": "; ".join(place.get("bring") or []), "travel_estimate": minutes,
                "why_unmatched": WHY[t["match"]["method"]],
                "exists": "", "food_program": "", "open_that_day": "", "documents_ok": "", "serves_person": "",
                "verdict": "", "notes": ""})
    rows.sort(key=lambda r: (r["place"].lower(), r["case"]))
    out = ROOT / "reports" / "unmatched-check.csv"
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    print(len(rows), "rows,", len({(r['place'], r['address']) for r in rows}), "places ->", out)
    print("phone:", sum(bool(r["phone"]) for r in rows), "web:", sum(bool(r["web"]) for r in rows),
          "travel:", sum(bool(r["travel_estimate"]) for r in rows))


if __name__ == "__main__":
    main()
