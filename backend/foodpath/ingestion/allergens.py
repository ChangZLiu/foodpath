"""Food allergens from USDA ingredient lists: foodpath/data/nutrition/allergens.json.gz, for the allergy checks
(core/allergy.py).

Ingredients come from the USDA FNDDS "FNDDS Ingredients" tables (the standard recipe behind each FNDDS food code),
newest release that has the food first, and from the NGQA benchmark's food -> ingredient edges (which NGQA took from
the same FNDDS tables). An ingredient that is itself an FNDDS food (a sub-recipe) is expanded. Each ingredient name is
matched against ALLERGEN_RULES; the evidence (which ingredient names matched) is kept so the app can say why.

These are standard recipes, not product labels: a brand's product can differ, so the app always says to check the
label, and a food with no ingredient list is "not known", never "safe".

    python -m foodpath.ingestion.allergens OUT.json.gz FNDDS_2017-2018.xlsx [FNDDS_2021-2023.xlsx ...] [--ngqa NGQA_benchmark.csv]
"""
from __future__ import annotations

import argparse
import ast
import csv
import gzip
import json
import re
from pathlib import Path

MAX_DEPTH = 3
MAX_NAMES = 40            # ingredient names kept per food (for "other" allergies)

# allergen id -> (pattern on the ingredient name, pattern that cancels it). Names are USDA SR / FNDDS descriptions.
_NUT = r"almond|walnut|pecan|cashew|pistachio|hazelnut|filbert|macadamia|brazil ?nut|pine ?nut|pignoli|chestnut|praline|marzipan|\bnuts?\b"
ALLERGEN_RULES: dict[str, tuple[str, str]] = {
    "milk": (r"\bmilk|cheese|butter\b|buttermilk|\bcream|yogurt|yoghurt|whey|casein|\bghee|kefir|custard|pudding|ice cream|"
             r"lactose|dairy|cheddar|mozzarella|parmesan|ricotta|chocolate, milk|milk chocolate|alfredo|queso",
             r"peanut butter|nut butter|almond butter|cashew butter|sesame butter|seed butter|sunflower butter|soy ?nut butter|"
             r"pecan butter|hazelnut butter|apple butter|cocoa butter|shea|coconut milk|coconut cream|"
             r"soymilk|soy milk|almond milk|rice milk|oat milk|cream of tartar|non-?dairy|milkfish|butternut|butterbur|"
             r"butterhead|buttered popcorn flavor|lactose free milk substitute|cream substitute, powdered|ice cream cone"),
    "egg": (r"\begg|mayonnaise|meringue|eggnog|albumen", r"eggplant|egg substitute, liquid or frozen, fat free|egg-?free"),
    "fish": (r"\bfish|salmon|tuna|\bcod\b|codfish|tilapia|catfish|trout|halibut|pollock|haddock|sardine|anchov|herring|mackerel|"
             r"flounder|\bsole\b|perch|\bbass\b|whitefish|\bcarp\b|mahi|swordfish|snapper|grouper|pike|\broe\b|caviar|"
             r"worcestershire|surimi|whiting|orange roughy|bonito",
             r"shellfish|fish sticks? substitute"),
    "shellfish": (r"shrimp|prawn|crab|lobster|crayfish|crawfish|langoustine|\bclam|oyster|mussel|scallop|squid|calamari|"
                  r"octopus|abalone|conch|snail|escargot|shellfish", r"crabapple|crab apple"),
    "tree_nuts": (_NUT, r"coconut|water chestnut|nutritional|nutrition|\bnuts?, (?:pea|ground)|cream of nut"),
    "peanuts": (r"peanut|groundnut", r"peanut oil, refined|without peanuts|no peanuts|peanut-?free"),
    "wheat": (r"wheat|\bflour|bread|bun\b|buns\b|roll\b|rolls\b|pasta|macaroni|spaghetti|noodle|semolina|durum|bulgur|couscous|"
              r"farina|seitan|cracker|breading|biscuit|cookie|cake|pastry|pie crust|pizza|tortilla, flour|pretzel|croissant|"
              r"muffin|waffle|pancake|bagel|crouton|stuffing|graham|matzo|wonton|dumpling|soy sauce|teriyaki|bran\b|"
              r"cereals ready-to-eat|cereal, ready-to-eat",
              r"buckwheat|rice flour|corn ?flour|cornmeal|potato flour|soy flour|almond flour|coconut flour|chickpea flour|"
              r"rice noodle|cellophane noodle|rice cake|corn tortilla|tortilla, corn|corn bread|rice cracker|tamari|gluten-?free|"
              r"rice krispies|corn flakes|cream of wheat substitute"),
    "soy": (r"\bsoy|soya|tofu|tempeh|edamame|\bmiso|natto|lecithin|textured vegetable protein|teriyaki",
            r"soybean oil|oil, soybean|oil, industrial, soy|\boil\b[^,]*,[^,]*\bsoy|vegetable oil|soy-?free"),
    "sesame": (r"sesame|tahini|\bbenne\b|halva|hummus", r"sesame oil, refined"),
    "gluten": (r"wheat|barley|\brye\b|malt|triticale|spelt|kamut|farro|seitan|brewer'?s yeast|\bbeer|\bflour|bread|pasta|"
               r"macaroni|spaghetti|noodle|semolina|durum|bulgur|couscous|cracker|cookie|cake|pastry|pizza|pretzel|bagel|"
               r"muffin|waffle|pancake|crouton|stuffing|soy sauce|cereals ready-to-eat",
               r"buckwheat|rice flour|corn ?flour|cornmeal|potato flour|almond flour|coconut flour|chickpea flour|rice noodle|"
               r"cellophane noodle|gluten-?free|malted milk powder substitute|corn tortilla|rice krispies|corn flakes|"
               r"rice cracker"),
}
_COMPILED = {a: (re.compile(p, re.I), re.compile(x, re.I) if x else None) for a, (p, x) in ALLERGEN_RULES.items()}


def allergens_in(name: str) -> set[str]:
    """The allergens an ingredient name points to (the rules above; a cancelling pattern wins)."""
    out = set()
    for a, (pat, cancel) in _COMPILED.items():
        if pat.search(name) and not (cancel and cancel.search(name)):
            out.add(a)
    return out


def read_fndds(path: str) -> dict[str, list[tuple[str, str]]]:
    """food code -> [(ingredient code, ingredient name), ...] from one FNDDS Ingredients workbook."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True)
    out: dict[str, list[tuple[str, str]]] = {}
    for r in wb[wb.sheetnames[0]].iter_rows(values_only=True):
        if not r or not isinstance(r[0], (int, float)) or not r[6]:
            continue
        out.setdefault(str(int(r[0])), []).append((str(int(r[5])) if isinstance(r[5], (int, float)) else str(r[5]), str(r[6])))
    return out


def read_ngqa(path: str) -> dict[str, set[str]]:
    """food code -> ingredient names, from the NGQA benchmark graphs' (food, has, ingredient) edges."""
    csv.field_size_limit(10 ** 9)
    out: dict[str, set[str]] = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                nodes = dict((i, n) for i, n in ast.literal_eval(row["node_list"]))
                edges = ast.literal_eval(row["edge_list"])
            except (ValueError, SyntaxError, KeyError):
                continue
            for a, rel, b in edges:
                na, nb = nodes.get(a, {}), nodes.get(b, {})
                if rel == "has" and isinstance(na.get("name"), int) and na.get("attr") != "user" and nb.get("name") == "ingredient":
                    out.setdefault(str(na["name"]), set()).add(str(nb["attr"]))
    return out


def expand(code: str, table: dict[str, list[tuple[str, str]]], depth: int = 0, seen: frozenset = frozenset()) -> list[str]:
    """All ingredient names of a food, sub-recipes (ingredients that are FNDDS foods themselves) expanded."""
    names = []
    for icode, name in table.get(code, []):
        names.append(name)
        if icode in table and icode not in seen and depth < MAX_DEPTH:
            names += expand(icode, table, depth + 1, seen | {code})
    return names


def build(fndds_paths: list[str], ngqa_path: str | None = None) -> dict:
    tables = [(Path(p).stem, read_fndds(p)) for p in fndds_paths]          # in priority order
    ngqa = read_ngqa(ngqa_path) if ngqa_path else {}
    foods: dict[str, dict] = {}
    codes = {c for _, t in tables for c in t} | set(ngqa)
    for code in sorted(codes):
        src, names = None, []
        for release, table in tables:
            if code in table:
                src, names = release, expand(code, table)
                break
        if code in ngqa:
            names += sorted(ngqa[code])
            src = src or "ngqa"
        names = list(dict.fromkeys(n.strip() for n in names if n and n.strip()))
        found: dict[str, list[str]] = {}
        for n in names:
            for a in allergens_in(n):
                found.setdefault(a, [])
                if len(found[a]) < 3:
                    found[a].append(n)
        foods[code] = {"src": src, "a": found, "i": names[:MAX_NAMES]}
    return {"version": "fndds-ngqa-1", "sources": [s for s, _ in tables] + (["ngqa"] if ngqa_path else []),
            "allergens": sorted(ALLERGEN_RULES), "foods": foods}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("out")
    p.add_argument("fndds", nargs="+", help="FNDDS Ingredients .xlsx files, highest priority first")
    p.add_argument("--ngqa")
    a = p.parse_args(argv)
    doc = build(a.fndds, a.ngqa)
    Path(a.out).write_bytes(gzip.compress(json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode(), mtime=0))
    n = len(doc["foods"])
    with_any = sum(1 for f in doc["foods"].values() if f["a"])
    print(f"{n} foods with ingredients ({with_any} with at least one allergen) from {', '.join(doc['sources'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
