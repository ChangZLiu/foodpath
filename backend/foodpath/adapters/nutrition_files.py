"""Loads the pantry-guide reference tables packaged in foodpath/data/nutrition/ (read once per process).

The food table is tagged here, once, from the thresholds in health_rules.json, and each pantry category gets its
foods (WWEIA category + description keywords from pantry_map.json), so building a guide is only set arithmetic."""
from __future__ import annotations

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path

from foodpath.core.engine.guide import NutritionTables, food_tags

DATA = Path(__file__).resolve().parents[1] / "data" / "nutrition"


def _json(name: str) -> dict:
    return json.loads((DATA / name).read_text())


def category_foods(cat: dict, by_wweia: dict) -> list:
    inc = re.compile(cat["include"], re.I) if cat.get("include") else None
    exc = re.compile(cat["exclude"], re.I) if cat.get("exclude") else None
    out = []
    for w in cat["wweia"]:
        for desc, tags in by_wweia.get(w, []):
            if (inc is None or inc.search(desc)) and not (exc and exc.search(desc)):
                out.append((desc, tags))
    return out


@lru_cache(maxsize=4)
def load(directory: str = str(DATA)) -> NutritionTables:
    d = Path(directory)
    foods_file = sorted(d.glob("foods-*.json.gz"))[-1]
    foods = json.loads(gzip.decompress(foods_file.read_bytes()))
    rules, pantry, living = (json.loads((d / n).read_text()) for n in ("health_rules.json", "pantry_map.json", "living_constraints.json"))
    unusable = frozenset(rules["unusable_tags"])
    by_wweia: dict = {}
    for f in foods["foods"]:
        if f["wweia"] is not None:
            by_wweia.setdefault(f["wweia"], []).append((f["desc"], food_tags(f["n"], rules["thresholds"], unusable)))
    categories = [{**c, "foods": category_foods(c, by_wweia)} for c in pantry["categories"]]
    version = "+".join((foods["version"], rules["version"], pantry["version"], living["version"]))
    sources = [{"name": "USDA FNDDS food and nutrient data, via GLEN-Bench (Huang et al., 2026)", "url": "https://github.com/J-Huang01/GLEN-Benchmark"},
               {"name": "Nutrient thresholds: NGQA (Zhang et al., ACL 2025)", "url": "https://arxiv.org/abs/2412.15547"}]
    return NutritionTables(version=version, thresholds=rules["thresholds"], unusable=unusable, conditions=rules["conditions"],
                           diets=rules["diets"], categories=categories, flags=living["flags"], assume=living["assume_when_eligibility"],
                           assume_reason=living["assume_reason"], sources=sources)


@lru_cache(maxsize=4)
def load_qa(directory: str = str(DATA)):
    """Nutrition Q&A knowledge: qa_rules.json (the spec's rule fixtures) + the FNDDS foods, tagged with its thresholds."""
    from foodpath.core.nutrition_qa.link import FoodIndex
    from foodpath.core.nutrition_qa.types import Food, QAKnowledge
    d = Path(directory)
    foods_file = sorted(d.glob("foods-*.json.gz"))[-1]
    raw = json.loads(gzip.decompress(foods_file.read_bytes()))
    rules = json.loads((d / "qa_rules.json").read_text())
    pantry = json.loads((d / "pantry_map.json").read_text())
    thresholds = rules["thresholds"]
    unusable = frozenset(f"low_{n}" for n, t in thresholds.items() if t["low"] == 0)   # "low" at 0 only means "none"
    by_wweia: dict = {}
    for f in raw["foods"]:
        if f["wweia"] is not None:
            by_wweia.setdefault(f["wweia"], []).append((f["desc"], f["id"]))
    cat_of: dict = {}
    categories = {}
    for c in pantry["categories"]:
        codes = [code for desc, code in category_foods(c, by_wweia)]
        descs = {code: desc for desc, code in category_foods(c, by_wweia)}
        for code in codes:
            cat_of.setdefault(code, c["id"])
        examples = []
        for ex in c.get("examples", []):
            hit = next((code for code in codes if re.search(ex["match"], descs[code], re.I)), None)
            if hit:
                examples.append(hit)
        categories[c["id"]] = {"name": c["label"], "codes": codes, "examples": examples}
    foods = {f["id"]: Food(code=f["id"], desc=f["desc"], n=f["n"], tags=food_tags(f["n"], thresholds, unusable),
                           category=cat_of.get(f["id"])) for f in raw["foods"]}
    sources = [{"name": "USDA FNDDS food and nutrient data, via GLEN-Bench (Huang et al., 2026)", "url": "https://github.com/J-Huang01/GLEN-Benchmark"},
               {"name": "Nutrient thresholds and condition rules: NGQA (Zhang et al., ACL 2025), as tabled in NG-Router (arXiv 2510.09854)",
                "url": "https://arxiv.org/abs/2510.09854"}]
    kb = QAKnowledge(version=f"{raw['version']}+{rules['version']}", thresholds=thresholds, unusable=unusable,
                     requirements=rules["requirements"], unknown_terms=rules["unknown_condition_terms"],
                     food_aliases=rules["food_aliases"], texts=rules["texts"], foods=foods, categories=categories, sources=sources)
    kb.index = FoodIndex(foods)
    kb.wweia = {f["id"]: (f["wweia"], f["wweia_desc"]) for f in raw["foods"]}   # FNDDS code -> WWEIA category (meal history)
    return kb
