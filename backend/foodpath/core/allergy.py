"""Allergy checks for food advice: the person's allergies (Account > Needs and health, stored with the health consent)
against a food's ingredients (USDA FNDDS standard recipes and the NGQA benchmark's ingredient lists, built by
ingestion/allergens.py into data/nutrition/allergens.json.gz).

The lists are standard recipes, not the label of the product someone is holding, so every alert says to check the
label, and a food without an ingredient list is "not known", never "safe". Deterministic: no model decides an alert."""
from __future__ import annotations

import gzip
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data" / "nutrition" / "allergens.json.gz"

# id -> how it is named in a sentence ("contains peanuts"); the order the account page lists them in
ALLERGENS: dict[str, str] = {
    "milk": "milk", "egg": "egg", "fish": "fish", "shellfish": "shellfish", "tree_nuts": "tree nuts",
    "peanuts": "peanuts", "wheat": "wheat", "soy": "soy", "sesame": "sesame", "gluten": "gluten",
}
MAX_OTHER = 10


@lru_cache(maxsize=1)
def table() -> dict[str, dict]:
    """FNDDS food code -> {"a": {allergen: [ingredient names]}, "i": [ingredient names]}; {} when the file is missing."""
    try:
        return json.loads(gzip.decompress(DATA.read_bytes()))["foods"]
    except (OSError, ValueError, KeyError):
        return {}


@dataclass(frozen=True)
class Allergies:
    """The person's allergies: ids from ALLERGENS, plus their own words for anything else ("strawberries")."""
    ids: tuple[str, ...] = ()
    other: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.ids or self.other)

    @classmethod
    def from_health(cls, health: dict | None) -> "Allergies":
        h = health or {}
        ids = tuple(a for a in ALLERGENS if a in set(h.get("allergies") or []))
        other = tuple(dict.fromkeys(" ".join(str(o).split())[:40] for o in h.get("allergies_other") or [] if str(o).strip()))
        return cls(ids, other[:MAX_OTHER])


@dataclass(frozen=True)
class Hit:
    known: bool                                         # the food has an ingredient list
    found: tuple[tuple[str, tuple[str, ...]], ...] = field(default=())   # (allergen name, ingredient names that show it)

    def __bool__(self) -> bool:
        return bool(self.found)


def _plural(term: str) -> str:
    t = re.escape(term.lower().strip())
    return rf"\b{t}(?:e?s)?\b" if not t.endswith("s") else rf"\b{t[:-1]}(?:e?s)?\b"


def check(code: str | None, allergies: Allergies) -> Hit:
    """Which of the person's allergies a food's standard recipe shows."""
    rec = table().get(code or "") if allergies else None
    if rec is None:
        return Hit(known=False)
    found = [(ALLERGENS[a], tuple(rec["a"][a][:2])) for a in allergies.ids if a in rec.get("a", {})]
    for term in allergies.other:
        pat = re.compile(_plural(term), re.I)
        names = tuple(n for n in rec.get("i", []) if pat.search(n))[:2]
        if names:
            found.append((term, names))
    return Hit(known=True, found=tuple(found))


def _short(name: str) -> str:
    """"Peanut butter, smooth style, with salt (Includes foods for USDA's ...)" -> "peanut butter, smooth style"."""
    s = re.sub(r"\s*\(.*?\)", "", name).strip()
    parts = [p.strip() for p in s.split(",")][:2]
    return ", ".join(parts).lower()


def alert(food: str, hit: Hit) -> str:
    """"Allergy alert: Peanut butter usually contains peanuts (its USDA standard recipe lists peanut butter, smooth
    style). You listed this as an allergy. Check the package label before eating it." ("" when nothing was found)."""
    if not hit:
        return ""
    what = [n for n, _ in hit.found]
    names = " and ".join(what) if len(what) < 3 else ", ".join(what[:-1]) + " and " + what[-1]
    shown = list(dict.fromkeys(_short(i) for _, ings in hit.found for i in ings))[:3]
    many = len(what) > 1
    return (f"Allergy alert: {food[:1].upper() + food[1:]} usually contains {names} (its USDA standard recipe lists "
            f"{'; '.join(shown)}). You listed {'these' if many else 'this'} as {'allergies' if many else 'an allergy'}. "
            f"Check the package label before eating it.")


def unknown(food: str) -> str:
    return (f"We don't have an ingredient list for {food}, so we can't check it for your allergies. "
            f"Check the package label.")
