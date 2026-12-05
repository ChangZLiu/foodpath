"""Pantry guide: what to take from the place in the plan, for this person (deterministic; no model calls).

Inputs: the person's health conditions and diets (from the consented, encrypted profile), living-situation limits
(no kitchen, no fridge, ...; stated, or assumed from the conversation's "homeless" eligibility), and the reference
tables in foodpath/data/nutrition/: a food table (USDA FNDDS foods, 16 nutrients per 100 g, via GLEN-Bench), health
rules (NGQA/GLEN thresholds and condition -> tag map, with reviewed overrides), a pantry-category map onto WWEIA food
categories, and living-situation flags.

For each pantry category the foods in it are tagged from the thresholds; the share that fits the person's "prefer"
tags and avoids their "limit" tags decides take / pick the right version / go easy. What a pantry has changes daily,
so the guide speaks in categories ("take canned beans if they have them") with real example foods, never promises
specific items. Every guide carries its basis (rules, assumptions, sources) and a not-medical-advice note."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

TAG_WORDS = {"high_sodium": "salt", "high_sugar": "sugar", "high_calorie": "calories", "high_saturated_fat": "saturated fat",
             "high_cholesterol": "cholesterol", "high_carb": "carbs"}
PREFER_WORDS = {"low_sodium": "low sodium or no salt added", "low_sugar": "unsweetened, or packed in juice or water",
                "low_carb": "lower in carbs", "high_iron": "iron-rich", "low_calorie": "lower in calories",
                "high_protein": "high in protein", "high_calorie": "higher in calories", "low_saturated_fat": "low fat",
                "low_cholesterol": "low cholesterol"}
VERSION_HINT = re.compile(r"\b(low sodium|reduced sodium|no salt added|unsweetened|juice pack|in juice|water pack|in water|"
                          r"whole wheat|whole grain|lowfat|low fat|fat free|nonfat|light)\b", re.I)
MEAL_SITE = re.compile(r"\b(meal|meals|kitchen|soup|dinner|lunch|breakfast|supper|cafe|café|dining|shelter)\b", re.I)
PANTRY_SITE = re.compile(r"\b(pantry|pantries|food bank|grocer|groceries|market|commodit|tefap|food box|distribution)\b", re.I)
MEAL_AVOID = {"diabetes": "Sweet drinks, desserts, white bread", "hypertension": "Salty soups, chips, processed meats",
              "low_sodium": "Salty soups, chips, processed meats", "liver_disease": "Salty soups, chips, processed meats",
              "ckd": "Salty soups, chips, processed meats", "dyslipidemia": "Fried foods, fatty meats, butter-heavy dishes"}
DISCLAIMER = ("General food guidance from public nutrition data, not medical advice. If a doctor or dietitian gave you a "
              "diet, follow theirs.")
INVENTORY_NOTE = "What the pantry has changes from day to day. Take these if you see them."
MAX_EXAMPLES = 3


@dataclass(frozen=True)
class NutritionTables:
    version: str
    thresholds: dict
    unusable: frozenset
    conditions: dict
    diets: dict
    categories: list                     # pantry_map categories, each with "foods": [(desc, frozenset(tags))]
    flags: dict
    assume: dict
    assume_reason: str
    sources: list


@dataclass
class GuideInputs:
    conditions: list[str] = field(default_factory=list)     # free text from the profile ("high blood pressure")
    dietary: list[str] = field(default_factory=list)
    living: list[str] = field(default_factory=list)         # stated living-situation flags (no_kitchen, ...)
    eligibility: list[str] = field(default_factory=list)    # from the conversation's search program and the profile


def food_tags(nutrients: dict, thresholds: dict, unusable: frozenset) -> frozenset:
    tags = set()
    for n, t in thresholds.items():
        v = nutrients.get(n)
        if v is None:
            continue
        if v <= t["low"]:
            tags.add(f"low_{n}")
        if v > t["high"]:
            tags.add(f"high_{n}")
    return frozenset(tags - unusable)


def _match(text: str, entries: dict) -> list[str]:
    low = text.strip().lower()
    return [k for k, e in entries.items() if any(re.search(r"\b" + re.escape(a) + r"\b", low) for a in e.get("aliases", []))]


def resolve(inputs: GuideInputs, t: NutritionTables) -> dict:
    """Profile text -> rule keys; living flags stated or assumed; what could not be used."""
    conds, diets, unknown = [], [], []
    for text in inputs.conditions + inputs.dietary:
        c, d = _match(text, t.conditions), _match(text, t.diets)
        conds += c
        diets += d
        if not (c or d):
            unknown.append(text)
    stated = [f for f in inputs.living if f in t.flags]
    assumed = []
    for tag, flags in t.assume.items():
        if tag in inputs.eligibility:
            assumed += [f for f in flags if f not in stated and f not in assumed]
    allergy = any(re.search(r"allerg", x, re.I) for x in inputs.conditions + inputs.dietary)
    nut_allergy = any(re.search(r"\b(peanut|nut|tree nut)s?\b", x, re.I) for x in inputs.conditions + inputs.dietary if re.search(r"allerg", x, re.I))
    return {"conditions": list(dict.fromkeys(conds)), "diets": list(dict.fromkeys(diets)), "living": stated, "assumed": assumed,
            "unknown": [u for u in unknown if not re.search(r"allerg", u, re.I)], "allergy": allergy, "nut_allergy": nut_allergy}


def site_kind(site) -> str | None:
    if site is None or "Food Assistance" not in site.categories:
        return None
    if site.food_format == "hot meal served":
        return "meal"
    if site.food_format in ("client choice", "pre-packed box", "drive-thru boxes", "groceries delivered", "carryout bag"):
        return "pantry"
    if MEAL_SITE.search(site.name) and not PANTRY_SITE.search(site.name):
        return "meal"
    return "pantry"


def _short(desc: str) -> str:
    head = desc.split(",")[0].strip()
    hint = VERSION_HINT.search(desc)
    return f"{head} ({hint.group(0).lower()})" if hint and hint.group(0).lower() not in head.lower() else head


def _fits(tags, rules: list) -> bool:
    """Every condition is satisfied: none of its limit tags, and one of its prefer tags when it has any."""
    return all(not (tags & lim) and (not pre or bool(tags & pre)) for pre, lim in rules)


def _examples(cat: dict, rules: list, limit: set) -> list[str]:
    """Curated example foods that have a version fitting the person (named with that version, e.g. "Black beans (low
    sodium)"); without curated examples, the shortest fitting FNDDS names."""
    out = []
    for ex in cat.get("examples", []):
        pat = re.compile(ex["match"], re.I)
        versions = [(d, tg) for d, tg in cat["foods"] if pat.search(d)]
        good = [d for d, tg in versions if _fits(tg, rules)]
        neutral = [d for d, tg in versions if not (tg & limit)]
        if good or neutral or not versions:
            better = [d for d, tg in versions if not (tg & limit)] if len(neutral) < len(versions) else good
            hint = next((VERSION_HINT.search(d).group(0).lower() for d in good + better if VERSION_HINT.search(d)), None)
            out.append(f"{ex['name']} ({hint})" if hint and rules and len(neutral) < len(versions) else ex["name"])
    if cat.get("examples"):
        return out[:MAX_EXAMPLES]
    good = sorted((d for d, tg in cat["foods"] if _fits(tg, rules)), key=lambda d: (not VERSION_HINT.search(d), len(d)))
    for d in good:
        s = _short(d)
        if s.lower() not in {o.lower() for o in out}:
            out.append(s)
        if len(out) == MAX_EXAMPLES:
            break
    return out


def _stat_foods(cat: dict) -> list:
    """Foods that describe the category: the curated examples' matches when there are any (plain pantry forms), else all."""
    pats = [re.compile(e["match"], re.I) for e in cat.get("examples", [])]
    chosen = [(d, tg) for d, tg in cat["foods"] if any(p.search(d) for p in pats)] if pats else []
    return chosen or cat["foods"]


def _words(tags, table) -> str:
    w = list(dict.fromkeys(table[x] for x in tags if x in table))
    return " and ".join(w)


def build_guide(site, inputs: GuideInputs, t: NutritionTables) -> dict | None:
    kind = site_kind(site)
    if kind is None:
        return None
    r = resolve(inputs, t)
    rules = [t.conditions[c] for c in r["conditions"]] + [t.diets[d] for d in r["diets"]]
    prefer = {x for rule in rules for x in rule.get("prefer", [])}
    limit = {x for rule in rules for x in rule.get("limit", [])}
    excluded_attrs = {a for rule in rules for a in rule.get("exclude_attrs", [])}
    flags = r["living"] + r["assumed"]
    skip_attrs = {a: t.flags[f]["skip_reason"] for f in flags for a in t.flags[f].get("skip_attrs", [])}
    adjust = {a: msg for f in flags for a, msg in t.flags[f].get("adjust_attrs", {}).items()}
    labels = [t.conditions[c]["label"] for c in r["conditions"]] + [t.diets[d]["label"] for d in r["diets"]]
    salt = bool(limit & {"high_sodium"})
    sugar = bool(limit & {"high_sugar"})
    basis = {"rules_version": t.version, "conditions": labels, "living": [t.flags[f]["label"] for f in r["living"]],
             "assumed": [t.flags[f]["label"] for f in r["assumed"]], "not_used": r["unknown"], "sources": t.sources}
    tips = [tip for rule in rules for tip in rule.get("meal_tips" if kind == "meal" else "tips", [])]
    tips += [t.flags[f]["tip"] for f in flags if t.flags[f].get("tip")]
    if r["allergy"]:
        tips.append("Allergen information isn't listed here. Check every label and ask the staff before you take or eat anything.")
    if kind == "meal" and any(rule.get("care_team") for rule in rules):
        tips += [tip for rule in rules if rule.get("care_team") for tip in rule.get("tips", [])]
    assumptions = [t.assume_reason] if r["assumed"] else []

    if kind == "meal":
        title = ("Low-sugar, low-salt hot meal" if salt and sugar else "Low-sugar hot meal" if sugar else
                 "Low-salt hot meal" if salt else "Hot meal")
        avoid = ", ".join(dict.fromkeys(MEAL_AVOID[k] for k in r["conditions"] + r["diets"] if k in MEAL_AVOID))
        reason = (f"Because of your {', '.join(labels).lower()}, ask for the options lower in {_words(limit, TAG_WORDS)}."
                  if labels and limit else "A hot meal there needs no cooking or storage.")
        return {"kind": "meal", "title": title, "reason": reason, "avoid": avoid, "take": [], "pick": [], "go_easy": [],
                "skip": [], "tips": list(dict.fromkeys(tips)), "assumptions": assumptions, "basis": basis, "note": DISCLAIMER}

    take, pick, go_easy, skip = [], [], [], []
    rule_go_easy = {k: v for rule in rules for k, v in rule.get("go_easy_categories", {}).items()}
    tag_rules = [(set(rule.get("prefer", [])), set(rule.get("limit", []))) for rule in rules if rule.get("prefer") or rule.get("limit")]
    for cat in t.categories:
        attrs = set(cat.get("attrs", []))
        if attrs & excluded_attrs:
            continue
        if r["nut_allergy"] and cat["id"] in ("peanut_butter", "nuts_seeds"):
            skip.append({"category": cat["id"], "label": cat["label"], "why": "you mentioned a nut allergy"})
            continue
        hit = next((a for a in attrs if a in skip_attrs), None)
        if hit:
            skip.append({"category": cat["id"], "label": cat["label"], "why": skip_attrs[hit]})
            continue
        foods = _stat_foods(cat)
        n = len(foods) or 1
        # foods that need cooking reach the person uncooked (dry rice, raw eggs): FNDDS values are "as eaten", usually
        # cooked with salt, so for them the cook decides the salt: the sodium limit is not applied, a tip is given instead
        cook_salt = "needs_cooking" in attrs and "high_sodium" in limit
        rules_c = [(pre - {"low_sodium"}, lim - {"high_sodium"}) for pre, lim in tag_rules] if cook_salt else tag_rules
        limit_c = limit - {"high_sodium"} if cook_salt else limit
        bad = sum(1 for _, tags in foods if tags & limit_c) / n                # high in something to limit
        fit = sum(1 for _, tags in foods if _fits(tags, rules_c)) / n           # meets every condition
        notes = [adjust[a] for a in attrs if a in adjust] + (["Cook it without adding salt."] if cook_salt else [])
        entry = {"category": cat["id"], "label": cat["label"], "why": cat["why"], "examples": _examples(cat, rules_c, limit_c),
                 "notes": notes, "fit": round(fit, 2)}
        high_in = _words({x for _, tg in foods for x in tg} & limit_c, TAG_WORDS)
        if cat["id"] in rule_go_easy:
            go_easy.append({**entry, "examples": [], "why": rule_go_easy[cat["id"]]})
        elif cat["staple"] >= 5:                     # sweets and soda: never steered toward, whatever else applies
            go_easy.append({**entry, "examples": [], "why": f"often high in {high_in}" if high_in else
                            "fine as a treat, but staples will keep you full longer"})
        elif limit_c and bad >= 0.9:                    # (nearly) every version is high: no good one to point to
            go_easy.append({**entry, "examples": [], "why": f"most of these are high in {high_in}"})
        elif not rules_c or fit >= 0.5 or (bad < 0.2 and (not any(pre for pre, _ in rules_c) or fit >= 0.2)):
            take.append(entry)
        else:
            pick.append({**entry, "why": f"{cat['why']}; pick versions that are {_words(prefer or {x.replace('high_', 'low_') for x in limit}, PREFER_WORDS)}"})
    take.sort(key=lambda e: (next(c["staple"] for c in t.categories if c["id"] == e["category"]), -e["fit"]))
    no_cook = any(f == "no_kitchen" for f in flags)
    title = ("Groceries for low-sugar, low-salt meals" if salt and sugar else "Groceries for low-sugar meals" if sugar else
             "Groceries for low-salt meals" if salt else "No-cook groceries" if no_cook else "Groceries for several days")
    if no_cook and (salt or sugar):
        title = "No-cook " + title[0].lower() + title[1:]
    why = []
    if labels:
        why.append(f"Picked for your {', '.join(labels).lower()}")
    if flags:
        why.append("things you can eat without " + " or ".join(
            {"no_kitchen": "cooking", "no_refrigeration": "a fridge", "no_can_opener": "a can opener",
             "limited_storage": "much storage", "dental_problems": "hard chewing"}[f] for f in flags if f != "limited_storage" or len(flags) == 1))
    reason = ("; ".join(why) + ". " if why else "Staples that keep for several days. ") + INVENTORY_NOTE
    return {"kind": "pantry", "title": title, "reason": reason, "avoid": ", ".join(e["label"] for e in go_easy),
            "take": take, "pick": pick, "go_easy": go_easy, "skip": skip, "tips": list(dict.fromkeys(tips)),
            "assumptions": assumptions, "basis": basis, "note": DISCLAIMER}
