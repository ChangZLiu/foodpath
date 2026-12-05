"""What someone ate, from a few sentences: foods with a meal, a rough amount, an FNDDS food and its WWEIA category.

1. One model call reads the sentences into [{meal, food, amount, unit, size}] (structure only, no nutrition). Every food
   it returns must be words the person wrote (as the nutrition answers' post-check): an invented food is dropped.
2. Each food is linked to FNDDS by code (nutrition_qa/link.py), the same link the pick list uses. Several close
   matches are offered as options (the person picks); no match is kept as "not in our data", never guessed.
3. The amount becomes servings and grams from a small unit table (a cup, a slice, a can, "a few", "a big bowl"),
   or the food group's usual serving when none is said; anything not said is marked approximate.
Without the model (down, too slow, unusable reply) a plain scan of the sentences does steps 1-3 on its own.
Nutrients are FNDDS per-100 g values times the grams: an estimate, shown as one."""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass

from foodpath.core.models import LLMRequest
from foodpath.core.nutrition_qa.link import link_food
from foodpath.core.nutrition_qa.text import mention_tokens, tokens
from foodpath.core.nutrition_qa.types import QAKnowledge

MEALS = ("breakfast", "lunch", "dinner", "snack", "other")   # other: not said
MAX_ITEMS = 20
MAX_TEXT = 1000
PARSE_TIMEOUT_S = 20
NUTRIENTS = ("calorie", "protein", "carb", "sugar", "fiber", "saturated_fat", "sodium")

# grams in one of each unit (FNDDS-style household measures, rounded); None = the food's own usual serving
UNIT_G: dict[str, float | None] = {
    "cup": 200, "bowl": 300, "plate": 350, "slice": 35, "can": 350, "glass": 240, "bottle": 500, "carton": 240,
    "tbsp": 15, "tsp": 5, "handful": 30, "oz": 28, "lb": 454, "g": 1, "packet": 40, "bar": 45, "box": 200,
    "piece": None, "serving": None,
}
UNIT_WORDS = {
    "cups": "cup", "cup": "cup", "bowls": "bowl", "bowl": "bowl", "plates": "plate", "plate": "plate", "plateful": "plate",
    "slices": "slice", "slice": "slice", "cans": "can", "can": "can", "glasses": "glass", "glass": "glass",
    "bottles": "bottle", "bottle": "bottle", "cartons": "carton", "carton": "carton", "tablespoons": "tbsp",
    "tablespoon": "tbsp", "tbsp": "tbsp", "teaspoons": "tsp", "teaspoon": "tsp", "tsp": "tsp", "handfuls": "handful",
    "handful": "handful", "ounces": "oz", "ounce": "oz", "oz": "oz", "pounds": "lb", "pound": "lb", "lb": "lb",
    "grams": "g", "gram": "g", "g": "g", "packets": "packet", "packet": "packet", "packs": "packet", "pack": "packet",
    "bars": "bar", "bar": "bar", "boxes": "box", "box": "box", "pieces": "piece", "piece": "piece",
    "servings": "serving", "serving": "serving", "helpings": "serving", "helping": "serving",
}
SIZE = {"small": 0.7, "little": 0.7, "half": 0.5, "medium": 1.0, "large": 1.5, "big": 1.5, "huge": 2.0, "double": 2.0}
NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "a couple": 2, "couple": 2, "a few": 3, "few": 3, "several": 3, "some": 1, "half": 0.5,
           "a half": 0.5, "dozen": 12, "a dozen": 12}

# WWEIA category code ranges -> a food group (what the history shows and sums by)
GROUPS = [(1000, 2000, "dairy"), (2000, 2802, "protein"), (2802, 2900, "beans_nuts"), (3000, 3900, "mixed_dish"),
          (4000, 4900, "grains"), (5000, 5900, "snacks_sweets"), (6000, 6400, "fruit"), (6400, 6900, "vegetables"),
          (7000, 7100, "juice"), (7100, 7500, "drinks"), (7500, 7600, "alcohol"), (7700, 7900, "water"),
          (8000, 8900, "fats_condiments"), (9000, 9900, "baby_food")]
# a usual serving, in grams, by group (when no unit is said; "2 eggs" is two of these)
SERVING_G = {"dairy": 240, "protein": 85, "beans_nuts": 90, "mixed_dish": 300, "grains": 150, "snacks_sweets": 40,
             "fruit": 130, "vegetables": 90, "juice": 240, "drinks": 355, "alcohol": 355, "water": 240,
             "fats_condiments": 15, "baby_food": 100, "other": 150}
PIECE_G = {"2502": 50, "4202": 30, "4204": 40, "4206": 90, "4208": 45, "4402": 60, "4404": 40, "5504": 15, "5506": 70,
           "3602": 110, "3702": 220, "3703": 100, "3502": 200, "2606": 45, "2608": 45, "2604": 8, "6002": 180,
           "6004": 120, "6012": 140, "2204": 18, "3406": 30, "5702": 45, "5704": 15, "7302": 240, "7304": 240}   # by WWEIA code: one egg, a slice...


def group_of(wweia: int | None) -> str:
    if wweia is None:
        return "other"
    return next((g for lo, hi, g in GROUPS if lo <= wweia < hi), "other")


@dataclass
class Draft:
    meal: str
    food: str
    amount: float | None = None
    unit: str | None = None
    size: str | None = None
    name: str | None = None          # its name spelled right, in English ("soupt" -> "onion soup"): shown and looked up


# ---------- 1. reading the sentences ----------

SYSTEM = """You list the foods and drinks a person says they ate or drank. Reply with JSON only:
{"items": [{"meal": "breakfast|lunch|dinner|snack|unknown", "food": "...", "name": "...", "amount": number or null, "unit": "piece|slice|cup|bowl|plate|can|glass|bottle|tbsp|handful|packet|bar|serving|null", "size": "small|large|null"}]}
Rules: "food" is the person's own words for one food, typos included ("scrambled eggs", "a soda" -> "soda"); "name" is
that food's common English name, spelled correctly ("onion soupt" -> "onion soup", "avena" -> "oatmeal"). Two foods
joined by "and" are two items unless they are one dish ("rice and beans", "mac and cheese", "peanut butter and jelly
sandwich"). Amounts and units only when said ("two eggs" -> 2, "a bowl of" -> 1 bowl); never guess one. List every
food and drink. Leave out foods they skipped or did not eat. No other text."""


def prompt(text: str) -> list[dict]:
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}]


def _json(raw: str) -> dict | None:
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S)
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        return None


def _near(w: str, words: set[str]) -> bool:
    """The word, or a near-miss of it ("soupt" / "soup"): one letter added, dropped or changed, in words of 4+ letters."""
    if w in words:
        return True
    return len(w) >= 4 and any(abs(len(w) - len(x)) <= 1 and len(x) >= 3 and _one_edit(w, x) for x in words)


def _one_edit(a: str, b: str) -> bool:
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    if len(a) < len(b):
        a, b = b, a
    return any(a[:i] + a[i + 1:] == b for i in range(len(a)))


def said(food: str, text: str) -> bool:
    """The post-check: most words of the food are words the person wrote (plural or not, typos as written or fixed)."""
    words = set(tokens(text))
    want = [w for w in tokens(food) if w not in {"a", "an", "the", "of", "some"}]
    hits = sum(_near(w, words) for w in want)
    return bool(want) and hits >= max(1, len(want) - len(want) // 3)     # most of them: all of 1-2 words, 2 of 3...


def before(text: str, food: str, n: int = 5) -> list[str]:
    """The words just before the food in the person's text ("a couple of tacos" -> ["a", "couple", "of"])."""
    low = text.lower()
    first = (re.findall(r"[a-záéíóúñü]+", food.lower()) or [""])[0]
    m = re.search(r"\b" + re.escape(first), low) if first else None
    return re.findall(r"[a-z0-9/.]+", low[:m.start()])[-n:] if m else []


def read_model(raw: str, text: str, default: str = "other") -> list[Draft] | None:
    """The model's items, each checked against the text: the food must be the person's words, and its amount, unit and
    size count only when the words for them come just before it (the model adds "a bowl of" to rice otherwise)."""
    d = _json(raw)
    if not isinstance(d, dict) or not isinstance(d.get("items"), list):
        return None
    out = []
    for it in d["items"][:MAX_ITEMS]:
        if not isinstance(it, dict) or not isinstance(it.get("food"), str) or not said(it["food"], text):
            continue
        near = before(text, it["food"])
        stated = quantity(" ".join(near + ["x"])) if near else None          # what the words before it say
        amount = it.get("amount")
        amount = float(amount) if isinstance(amount, (int, float)) and 0 < amount <= 50 else None
        if amount is not None and not (stated and stated.amount):
            amount = None if amount == 1 else (amount if any(re.fullmatch(r"\d+(?:\.\d+)?", w) or w in NUMBERS for w in near) else None)
        unit = it.get("unit") if it.get("unit") in UNIT_G and any(UNIT_WORDS.get(w) == it.get("unit") for w in near) else None
        size = it.get("size") if it.get("size") in SIZE and it.get("size") in near else None
        said_meal = meal_in(text, it["food"], "")         # a meal word in its clause ("around noon") wins
        meal = said_meal or (it.get("meal") if it.get("meal") in MEALS else None)
        name = next((it[k].strip().lower() for k in ("name", "english") if isinstance(it.get(k), str) and 0 < len(it[k].strip()) <= 60), None)
        out.append(Draft(meal or meal_in(text, it["food"], default), it["food"].strip().lower(), amount, unit, size, name))
    return out


_MEAL_WORD = {"breakfast": "breakfast", "brunch": "breakfast", "morning": "breakfast", "lunch": "lunch", "noon": "lunch",
              "lunchtime": "lunch", "dinnertime": "dinner",
              "dinner": "dinner", "supper": "dinner", "evening": "dinner", "tonight": "dinner", "night": "dinner",
              "snack": "snack", "snacks": "snack", "dessert": "snack"}
_MEAL_RE = re.compile(r"\b(" + "|".join(_MEAL_WORD) + r")\b", re.I)
_CLAUSE_END = re.compile(r"[.;!?\n,]+")


def clauses(text: str, default: str = "other") -> list[tuple[int, int, str]]:
    """(start, end, meal) for each clause: the meal word in it ("eggs and toast for breakfast"), else the meal of the
    clause before ("For breakfast I had eggs, toast, and coffee"), else the one after, else `default`."""
    spans, at = [], 0
    for m in _CLAUSE_END.finditer(text):
        spans.append((at, m.start()))
        at = m.end()
    spans.append((at, len(text)))
    meals = [(_MEAL_WORD[m.group(1).lower()] if (m := _MEAL_RE.search(text[a:b])) else None) for a, b in spans]
    for i in range(1, len(meals)):                       # forward: a clause continues the meal before it
        meals[i] = meals[i] or meals[i - 1]
    for i in range(len(meals) - 2, -1, -1):              # then back: "Two eggs, toast for breakfast"
        meals[i] = meals[i] or meals[i + 1]
    return [(a, b, m or default) for (a, b), m in zip(spans, meals) if text[a:b].strip()]


def meal_in(text: str, food: str, default: str = "other") -> str:
    """The meal of the clause that mentions the food."""
    first = (re.findall(r"[a-z]+", food.lower()) or [""])[0]
    m = re.search(r"\b" + re.escape(first), text.lower()) if first else None
    if m is None:
        return default
    return next((meal for a, b, meal in clauses(text, default) if a <= m.start() < b), default)


# ---------- the fallback: a plain scan ----------

_SPLIT = re.compile(r"\s*(?:\band then\b|\bthen\b|\bplus\b|\balong with\b|\bwith\b|\band\b|&)\s*", re.I)
_LEAD = re.compile(r"^(?:(?:for|at)\s+(?:breakfast|brunch|lunch|dinner|supper|a snack|snack|dessert)\s*)?(?:yesterday\s*)?"
                   r"(?:(?:in the )?(?:morning|evening|afternoon)\s*)?(?:i\s+)?(?:also\s+)?"
                   r"(?:had|ate|drank|got|grabbed|made|cooked|eat|have|was|just|snacked on)?\s*", re.I)
_TAIL = re.compile(r"\s*(?:(?:for|at|as)\s+(?:a\s+)?(?:breakfast|brunch|lunch|dinner|supper|snack|dessert)|"
                   r"(?:around|at|about|by|in the)\s+(?:noon|night|midnight|lunchtime|dinnertime|morning|evening|afternoon|\d)|"
                   r"in the (?:morning|evening|afternoon)|yesterday|later|tonight)\b.*$", re.I)
_NOT_EATEN = re.compile(r"^(?:skipped|skip|didn'?t|did not|no|nothing|never|not|wasn'?t|forgot)\b", re.I)
_DISHES = ("mac and cheese", "macaroni and cheese", "rice and beans", "peanut butter and jelly", "pb and j", "bread and butter",
           "chips and salsa", "fish and chips", "biscuits and gravy", "pork and beans", "spaghetti and meatballs",
           "chicken and rice", "beans and rice", "ham and cheese", "eggs and bacon", "cookies and cream", "spaghetti with meatballs",
           "chicken with rice", "fish with rice")


def scan(text: str, default: str = "other") -> list[Draft]:
    out = []
    for a, b, meal in clauses(text, default):
        low, keep = text[a:b].lower(), {}
        for i, dish in enumerate(_DISHES):              # one dish, not two foods, before splitting on "and"
            if dish in low:
                low = low.replace(dish, f"dish{i}x")
                keep[f"dish{i}x"] = dish
        for part in _SPLIT.split(low):
            part = _LEAD.sub("", part.strip())
            if _NOT_EATEN.match(part.strip()):
                continue
            part = _TAIL.sub("", part).strip()
            for k, v in keep.items():
                part = part.replace(k, v)
            d = quantity(part) if part else None
            if d and mention_tokens(d.food) and len(d.food.split()) <= 5:
                d.meal = meal
                out.append(d)
    return out[:MAX_ITEMS]


def quantity(phrase: str) -> Draft | None:
    """'two big bowls of oatmeal' -> Draft(food='oatmeal', amount=2, unit='bowl', size='big')."""
    words = phrase.split()
    amount = size = unit = None
    i = 0
    while i < len(words):
        two = " ".join(words[i:i + 2])
        if amount is None and two in NUMBERS:
            amount, i = NUMBERS[two], i + 2
            continue
        w = words[i]
        if amount is None and re.fullmatch(r"\d+(?:\.\d+)?|\d+/\d+", w):
            n, _, dd = w.partition("/")
            amount = float(n) / float(dd) if dd and float(dd) else float(n)
        elif amount is None and w in NUMBERS:
            amount = NUMBERS[w]
        elif w in SIZE and size is None:
            size = w
        elif w in UNIT_WORDS and unit is None:
            unit = UNIT_WORDS[w]
        elif w in ("of", "my", "some"):
            pass
        else:
            break
        i += 1
    food = " ".join(words[i:]).strip()
    if not food:
        return None
    size = size if size in ("small", "little", "large", "big", "huge", "double") else None
    return Draft("snack", food, None if amount in (None, 1) and unit is None else float(amount or 1), unit, size)


# ---------- 2-3. linking and amounts ----------

# everyday meal words FNDDS names differently or that match many foods equally (as picks.PANTRY_WORDS): exact FNDDS names
ALIASES = {
    "scrambled eggs": "Egg omelet or scrambled egg, NS as to type of fat", "omelet": "Egg omelet or scrambled egg, NS as to type of fat",
    "omelette": "Egg omelet or scrambled egg, NS as to type of fat", "eggs": "Egg, whole, cooked, NS as to cooking method",
    "egg": "Egg, whole, cooked, NS as to cooking method", "toast": "Bread, white, toasted",
    "burger": "Hamburger, on white bun, 1 medium patty", "hamburger": "Hamburger, on white bun, 1 medium patty",
    "salad": "Lettuce, salad with assorted vegetables including tomatoes and/or carrots, no dressing",
    "green salad": "Lettuce, salad with assorted vegetables including tomatoes and/or carrots, no dressing",
    "lettuce salad": "Lettuce, salad with assorted vegetables including tomatoes and/or carrots, no dressing",
    "juice": "Fruit juice, NFS", "donut": "Doughnut, NFS", "doughnut": "Doughnut, NFS", "curry": "Chicken curry",
    "rice and beans": "Rice with beans", "beans and rice": "Rice with beans", "smoothie": "Fruit smoothie, NFS",
    "energy drink": "Energy Drink", "granola bar": "Cereal or Granola bar, NFS",
    "sub": "Turkey submarine sandwich, with cheese, lettuce, tomato and spread",
    "submarine sandwich": "Turkey submarine sandwich, with cheese, lettuce, tomato and spread",
    "chicken noodle soup": "Chicken or turkey noodle soup, canned or ready-to-serve",
    "cereal": "Cereal, ready-to-eat, NFS",
    "macaroni and cheese": "Macaroni or noodles with cheese", "mac and cheese": "Macaroni or noodles with cheese",
    "tuna": "Tuna, canned, water pack", "canned tuna": "Tuna, canned, water pack",
    "canned vegetables": "Mixed vegetables, cooked, from canned, NS as to fat added in cooking",
    "mixed vegetables": "Mixed vegetables, cooked, from canned, NS as to fat added in cooking",
}
_BY_DESC: dict[int, dict[str, str]] = {}


def _alias(food: str, kb: QAKnowledge) -> str | None:
    by = _BY_DESC.get(id(kb))
    if by is None:
        by = _BY_DESC[id(kb)] = {f.desc: c for c, f in kb.foods.items()}
    key = re.sub(r"^(?:a|an|some|the)\s+", "", food.lower()).strip()
    return by.get(ALIASES[key]) if key in ALIASES else None


def _plainest(codes: list[str], kb: QAKnowledge) -> str:
    """Among close matches, FNDDS's unspecified entry ("..., NFS") first, else the shortest name: the plain reading."""
    return min(codes, key=lambda c: (0 if "NFS" in kb.foods[c].desc else 1, len(kb.foods[c].desc)))

def item_for(d: Draft, kb: QAKnowledge) -> dict:
    name = d.name or d.food
    code, options = _alias(name, kb), []
    if code is None:
        link = link_food(name, kb)
        code, options = link.resolved, [c for c, _ in link.candidates if c in kb.foods][:4]
        if code is None and options:
            code = _plainest(options, kb)                # the plainest; the person can pick another
            options = [code] + [c for c in options if c != code]
    food = kb.foods.get(code) if code else None
    wweia = None
    if food is not None:
        wweia = _wweia(kb, code)
    group = group_of(wweia)
    servings = (d.amount or 1.0) * SIZE.get(d.size or "", 1.0)
    per = UNIT_G.get(d.unit or "")                      # "a bowl of", "2 slices" (a slice of pizza is not one of bread)
    if d.unit == "slice":
        per = PIECE_G.get(str(wweia), per)
    if per is None:                                      # foods counted in pieces (an egg, a slice of toast): one piece
        per = PIECE_G.get(str(wweia), SERVING_G[group])  # else the group's usual serving
    grams = round(servings * per)
    return {
        "meal": d.meal if d.meal in MEALS else "other", "food": d.name or d.food, "code": code,     # shown spelled right
        "matched": food.desc if food else None, "category": _wweia_desc(kb, code) if food else None, "group": group,
        "amount": d.amount, "unit": d.unit, "size": d.size, "servings": round(servings, 2), "grams_per_serving": round(per),
        "grams": grams, "approx": d.amount is None and d.unit is None,
        "options": [{"code": c, "label": kb.foods[c].desc} for c in options if c in kb.foods] if len(options) > 1 else [],
        "nutrients": nutrients(kb, code, grams),
    }


def _wweia(kb: QAKnowledge, code: str) -> int | None:
    return _wweia_table(kb).get(code, (None, None))[0]


def _wweia_desc(kb: QAKnowledge, code: str) -> str | None:
    return _wweia_table(kb).get(code, (None, None))[1]


def _wweia_table(kb: QAKnowledge) -> dict:
    """FNDDS code -> (WWEIA code, WWEIA name), attached by the loader (nutrition_files.load_qa)."""
    return getattr(kb, "wweia", None) or {}


def nutrients(kb: QAKnowledge, code: str | None, grams: float) -> dict:
    food = kb.foods.get(code) if code else None
    if food is None:
        return {}
    return {k: round(food.n[k] * grams / 100, 1) for k in NUTRIENTS if isinstance(food.n.get(k), (int, float))}


def recompute(item: dict, kb: QAKnowledge) -> dict:
    """A confirmed item from the app: its food (one of the options, or as parsed) and servings decide grams and
    nutrients again here; nothing the app sends is taken as a nutrient value."""
    code = item.get("code") if item.get("code") in kb.foods else None
    wweia = _wweia(kb, code) if code else None
    group = group_of(wweia)
    servings = min(max(float(item.get("servings") or 1), 0.25), 20)
    per = min(max(float(item.get("grams_per_serving") or SERVING_G[group]), 1), 1500)
    grams = round(servings * per)
    meal = item.get("meal") if item.get("meal") in MEALS else "other"
    return {"meal": meal, "food": str(item.get("food") or (kb.foods[code].desc if code else ""))[:80], "code": code,
            "matched": kb.foods[code].desc if code else None, "category": _wweia_desc(kb, code) if code else None,
            "group": group, "servings": round(servings, 2), "grams_per_serving": round(per), "grams": grams,
            "approx": bool(item.get("approx")), "nutrients": nutrients(kb, code, grams)}


async def parse_text(text: str, kb: QAKnowledge, llm=None, default_meal: str = "other") -> tuple[list[dict], str]:
    """(items, how): how is "model" or "scan" (the fallback)."""
    text = text.strip()[:MAX_TEXT]
    drafts = None
    if llm is not None:
        try:
            res = await asyncio.wait_for(llm.complete(LLMRequest(role="meal_parse", messages=prompt(text), max_tokens=500,
                                                                 temperature=0.0, purpose="meal_parse")), PARSE_TIMEOUT_S)
            drafts = read_model(res.text, text, default_meal)
        except Exception:
            drafts = None
    how = "model" if drafts else "scan"
    scanned = scan(text, default_meal)
    if not drafts:                                       # the scan alone: a long phrase that links to nothing is not a food
        return [i for i in (item_for(d, kb) for d in scanned) if i["code"] or len(i["food"].split()) <= 2], how
    items = [item_for(d, kb) for d in drafts]
    have = {w for d in drafts for w in tokens(d.food)} | {i["code"] for i in items if i["code"]}
    for d in scanned:                                    # a food the model left out ("and a large coke"): from the scan,
        extra = item_for(d, kb)                          # when it links to one food and overlaps nothing listed
        if extra["code"] and not extra["options"] and extra["code"] not in have and not set(tokens(d.food)) & have:
            items.append(extra)
            have |= set(tokens(d.food)) | {extra["code"]}
    return items[:MAX_ITEMS], how


def from_photo(found: list[dict], kb: QAKnowledge, meal: str) -> list[dict]:
    """The photo's suggestions as items: one serving each, approximate (a photo says nothing about amounts)."""
    return [{**item_for(Draft(meal if meal in MEALS else "other", f["mention"]), kb), "photo_label": f["label"],
             "score": f["score"]} for f in found]
