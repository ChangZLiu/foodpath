"""Item categories. They are the pantry-guide categories (foodpath/data/nutrition/pantry_map.json), so an item a pantry
publishes maps straight onto the categories FoodPath's food guide already reasons about. "other" holds anything that
fits none of them (baby formula, hygiene items, ...); FoodPath ignores it when matching food."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

PANTRY_MAP = Path(__file__).resolve().parents[1] / "data" / "nutrition" / "pantry_map.json"
OTHER = {"id": "other", "label": "Other (not in a food category)", "hint": "non-food items, baby formula, anything else"}


@lru_cache(maxsize=1)
def categories() -> tuple[dict, ...]:
    doc = json.loads(PANTRY_MAP.read_text())
    out = [{"id": c["id"], "label": c["label"], "hint": c.get("why", "")} for c in doc["categories"]]
    return tuple(out + [OTHER])


@lru_cache(maxsize=1)
def category_ids() -> frozenset[str]:
    return frozenset(c["id"] for c in categories())


def version() -> str:
    return json.loads(PANTRY_MAP.read_text())["version"]


def label(cid: str) -> str:
    return next((c["label"] for c in categories() if c["id"] == cid), cid)
