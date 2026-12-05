"""GLEN-Bench food table -> the packaged foods file used by the pantry guide.

    python -m foodpath.ingestion.food_convert <GLEN-Benchmark>/data/final_food_list.csv \\
        foodpath/data/nutrition/foods-glen-<commit>.json.gz --source "GLEN-Benchmark@<commit>"

Keeps, per food: the USDA FNDDS food code and description, the WWEIA food category, 16 nutrients per 100 g and the
price per 100 g. GLEN's precomputed low_/high_ tag columns are dropped: the guide recomputes tags from the thresholds
in health_rules.json, so the rule that decides a tag is visible and versioned in one place. NHANES person-level files
in the same repository are not used. Provenance and permission: foodpath/data/nutrition/SOURCES.md."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import time
from pathlib import Path

NUTRIENTS = ("calorie", "protein", "carb", "sugar", "fiber", "saturated_fat", "cholesterol", "sodium", "calcium", "phosphorus",
             "potassium", "iron", "folic_acid", "vitamin_c", "vitamin_d", "vitamin_b12")


def _num(v):
    return round(float(v), 4) if str(v or "").strip() else None


def convert(csv_path: Path, source: str) -> tuple[dict, dict]:
    foods, rejects = [], []
    with open(csv_path, newline="", encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):
            try:
                nutr = {n: _num(r[n]) for n in NUTRIENTS}
                if any(v is None or v < 0 for v in nutr.values()):
                    raise ValueError("missing or negative nutrient")
                foods.append({"id": str(int(float(r["food_id"]))), "desc": r["food_desc"].strip(),
                              "wweia": int(float(r["WWEIA_id"])) if r["WWEIA_id"] else None, "wweia_desc": r["WWEIA_desc"].strip(),
                              "n": nutr, "price_100g": _num(r.get("price_100gm"))})
            except (KeyError, ValueError) as e:
                rejects.append({"line": i, "food_id": r.get("food_id", ""), "error": str(e)[:120]})
    doc = {"version": Path(source).name.replace("@", "-"), "source": source, "per": "100 g", "nutrients": list(NUTRIENTS),
           "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "foods": foods}
    return doc, {"accepted": len(foods), "rejected": len(rejects), "rejects": rejects[:50]}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("csv")
    p.add_argument("out")
    p.add_argument("--source", required=True)
    a = p.parse_args(argv)
    doc, manifest = convert(Path(a.csv), a.source)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_bytes(gzip.compress(json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode(), mtime=0))
    print(json.dumps({k: v for k, v in manifest.items() if k != "rejects"}), manifest["rejects"][:3])
    return 0 if manifest["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
