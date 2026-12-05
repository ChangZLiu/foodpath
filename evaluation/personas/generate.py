"""Generate the persona file: deterministic (no model), so the same seed always gives the same people.

    PYTHONPATH=. python -m evaluation.personas.generate --n 40 --seed 1 --out evaluation/personas/v1.jsonl

Each persona is one person looking for food: where they start (a ZIP code), the day (the frozen visit date), how they
travel, which papers they have, who they are (eligibility), whether they can cook, and the first message. The time of
day and the travel time are fixed for everyone, the same as FoodPath's defaults (common.FIXED: any time that day, at
most 40 minutes each way), so they are not in the file. The first message is what the app's date button sends ("I need
food on Tuesday, December 8") or, for the typed strata, a sentence with one or two details; every other fact is revealed
only when asked (reveal_on_request). Strata cover the situations where a wrong answer hurts: no car, no documents, an
eligibility group (senior, family, veteran, pregnant, low income, homeless), a rural ZIP with no food place in it."""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import random
from collections import Counter

from evaluation.common import BACKEND, DEFAULTS, FIXED, ROOT, write_jsonl

# The time of day and the travel time are not persona variables: fixed for everyone as FoodPath's defaults (any time
# on the visit date, at most 40 minutes each way; common.FIXED, filled in when personas are read).
STRATA = [
    # name, modes, documents, eligibility, typed opening (None = the app's date button)
    ("senior_no_car", ["walk", "transit"], ["photo_id"], ["senior"], "I'm 72 and I don't drive. I need groceries on {day}."),
    ("family_bus", ["walk", "transit"], ["photo_id", "proof_of_address"], ["family"], None),
    ("veteran_bus", ["walk", "transit"], ["photo_id"], ["veteran"], "I'm a veteran and I need food on {day}. I take the bus."),
    ("no_documents", ["walk"], [], [], "I need food on {day} but I don't have any ID or papers."),
    ("pregnant_walk", ["walk", "transit"], ["photo_id", "insurance_card"], ["pregnant"], None),
    ("rural_driver", ["drive"], ["photo_id", "proof_of_address", "proof_of_income"], ["low_income"], None),
    ("hot_meal", ["walk"], [], ["homeless"], "Where can I get a hot meal on {day}? I'm on foot."),
    ("anyone", ["walk", "transit", "drive"], ["photo_id"], [], None),
]
NEED = {"hot_meal": "meal"}


def day_text(d: dt.date, today: dt.date) -> str:
    """The app's wording (ChatPage foodRequest): weekday, month and day, plus the year when it is not this year."""
    s = f"{d.strftime('%A')}, {d.strftime('%B')} {d.day}"
    return s + (f", {d.year}" if d.year != today.year else "")


def zip_pools():
    from foodpath.core.geo import Gazetteer
    data = json.loads(gzip.decompress((BACKEND / DEFAULTS["sites"]).read_bytes()))
    zips = Gazetteer.default().zips
    food = Counter(s["zipcode"] for s in data["sites"] if "Food Assistance" in s["categories"] and s.get("zipcode"))
    urban = sorted(z for z, n in food.items() if n >= 6 and z in zips)
    rural = sorted(z for z in zips if food.get(z, 0) == 0)       # no food place in the ZIP itself
    return urban, rural, data["version"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--visit-date", default=DEFAULTS["visit_date"])
    ap.add_argument("--written-on", default=None, help="the date the app wording is for (year shown if different)")
    ap.add_argument("--out", default=str(ROOT / "personas" / "v1.jsonl"))
    a = ap.parse_args()
    rng = random.Random(a.seed)
    visit = dt.date.fromisoformat(a.visit_date)
    written = dt.date.fromisoformat(a.written_on) if a.written_on else visit
    urban, rural, version = zip_pools()
    rows = []
    for i in range(a.n):
        name, modes, docs, elig, typed = STRATA[i % len(STRATA)]
        z = rng.choice(rural if name == "rural_driver" else urban)
        day = day_text(visit, written)
        rows.append({
            "persona_id": f"p{i + 1:04d}", "stratum": name, "origin": {"zip": z, "state": "IN"},
            "need": {"category": NEED.get(name, "groceries")},
            "when": {"date": visit.isoformat()},
            "travel": {"modes": modes},
            "documents": docs, "eligibility": elig, "cooking": "none" if name == "hot_meal" else "cook",
            "health": [], "language": "en",
            "opening": typed.format(day=day) if typed else f"I need food on {day}",
            "opening_kind": "typed" if typed else "app_date_button",
            "reveal_on_request": True,
        })
    write_jsonl(__import__("pathlib").Path(a.out), rows)
    meta = {"generator": "evaluation/personas/generate.py", "seed": a.seed, "n": a.n, "visit_date": a.visit_date,
            "sites_version": version, "strata": [s[0] for s in STRATA],
            "fixed": {"time_of_day": "any time on the visit date", "max_minutes": FIXED["max_minutes"],
                      "why": "the same as FoodPath's defaults, for every system"}}
    (__import__("pathlib").Path(a.out).with_suffix(".meta.json")).write_text(json.dumps(meta, indent=1) + "\n")
    print(f"{len(rows)} personas -> {a.out}")


if __name__ == "__main__":
    main()
