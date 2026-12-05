"""Choosing the USDA (FNDDS) food a food name means, when the word rules are unsure: one model call for a whole list.

The rules in link.py resolve most names. A name stays unsure when they find several close foods, none, or a food that
does not contain the name's own food word (the safety check: "soda crackers" is not a soft drink, "hearty soups" not
heart). For those, code builds a short list of real FNDDS foods and one call asks the model to pick, per name, one
option number or "none". Only a listed option is accepted, so the model never invents a food, and the allergy and
health checks that follow still read USDA data. Without a model, or when the call fails, an unsure name stays
unmatched ("not checked"), never guessed."""
from __future__ import annotations

import asyncio
import json
import re

from foodpath.core.models import LLMRequest

from .link import DESCRIBING, _rank_heads, _spell, apply_aliases, link_food
from .text import stem
from .types import QAKnowledge

MAX_OPTIONS = 8
TIMEOUT_S = 10.0
_CACHE: dict[tuple[str, tuple[str, ...]], str | None] = {}     # (name, options) -> chosen code or None
_CACHE_MAX = 5000

SYSTEM = """You match food names, as a food pantry or a person writes them, to entries in the USDA food database.
For each numbered name you get numbered options (USDA food descriptions). Pick the option that is the same food, or the
closest everyday version of it. Dry, canned, boxed or cooked forms are the same food ("dry pasta" is pasta, cooked); a
mix or packet is the food it makes ("brownie mix" is brownies); a brand name is the food it is. Answer 0 only when no
option is that food, or the name is a whole group of foods ("beverages", "dairy", "snacks").
Never pick an option just because it shares a word ("soda crackers" are crackers, not soda).
Reply with JSON only: {"choices": {"1": <option number or 0>, "2": ...}}"""


# words for how food comes, never what it is ("pancake mix" is pancakes, "rice packets" rice)
_PACKAGING = {stem(w) for w in "mix mixes packet packets side sides assorted variety hearty box boxed cup cups bag bags can cans "
              "jar jars pack packs kit kits pouch pouches item items".split()}


def _noun(want: list[str]) -> str | None:
    """The name's own food word: its last word that only says what the food is ("canned beef ravioli" -> ravioli)."""
    return next((w for w in reversed(want) if w not in DESCRIBING and w not in _PACKAGING), None)


def trusted(name: str, code: str | None, kb: QAKnowledge) -> bool:
    """The rules' match keeps the name's food word (the safety check). Aliases count: "soda" is "soft drink"."""
    if not code:
        return False
    want = _spell(apply_aliases(name, kb), kb.index)
    noun = _noun(want)
    return noun is None or noun in kb.index.toks[code]


def options(name: str, kb: QAKnowledge) -> list[str]:
    """A short list of FNDDS foods the name could mean: the rules' own answer and candidates, then foods for the runs of
    its words that hold its food word, then for the other runs."""
    index = kb.index
    want = _spell(apply_aliases(name, kb), index)
    out: list[str] = []
    noun = _noun(want)
    # two words written as one in USDA names ("apple sauce" -> applesauce)
    joined = [[a + b] for a, b in zip(want, want[1:]) if a + b in index.by_token]
    runs = [want[i:i + n] for n in range(len(want), 0, -1) for i in range(len(want) - n + 1)]
    runs = joined + [r for r in runs if not all(w in DESCRIBING or w in _PACKAGING for w in r)]
    # runs holding the food word first, longest first; the rules' own answer comes after those
    first = [r for r in runs if noun in r or r in joined]
    rest = [r for r in runs if r not in first]
    link = link_food(name, kb)
    rules = [c for c in [link.resolved, *(c for c, _ in link.candidates)] if c]
    if link.category:
        rules += list(kb.categories[link.category].get("examples") or [])[:3]
    trusted_rules = [c for c in rules if noun is None or noun in index.toks[c]]
    out += trusted_rules
    for run in first + [None] + rest:
        if run is None:                  # then the rules' other answers, then the runs without the food word
            out += rules
            continue
        codes = index.matching(run)
        if not codes:
            continue
        for _, head in _rank_heads(index, codes, run)[:3]:
            members = [c for c in codes if index.head[c] == head]
            out.append(index.generic(members, set(run)))
        if len(dict.fromkeys(out)) >= MAX_OPTIONS:
            break
    return list(dict.fromkeys(out))[:MAX_OPTIONS]


def _prompt(names: list[str], opts: list[list[str]], kb: QAKnowledge) -> list[dict]:
    lines = []
    for i, (name, codes) in enumerate(zip(names, opts), 1):
        lines.append(f"{i}. {name}")
        lines += [f"   {j}) {kb.foods[c].desc}" for j, c in enumerate(codes, 1)]
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n".join(lines)}]


def _parse(text: str, opts: list[list[str]]) -> list[str | None] | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        choices = json.loads(m.group(0))["choices"] if m else None
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(choices, dict):
        return None
    out = []
    for i, codes in enumerate(opts, 1):
        v = choices.get(str(i))
        n = v if isinstance(v, int) else int(v) if isinstance(v, str) and v.strip().isdigit() else 0
        out.append(codes[n - 1] if 1 <= n <= len(codes) else None)
    return out


async def resolve(names: list[str], kb: QAKnowledge, llm=None) -> tuple[dict[str, str | None], object]:
    """name -> FNDDS code (None = no food fits / not checked) for every name, and the call's LLMResult (None when no
    call was made). Trusted rule matches are kept; the unsure rest go to one model call."""
    out: dict[str, str | None] = {}
    unsure: list[tuple[str, list[str]]] = []
    for name in dict.fromkeys(names):
        link = link_food(name, kb)
        if link.resolved and trusted(name, link.resolved, kb):
            out[name] = link.resolved
            continue
        opts = options(name, kb)
        key = (name.lower().strip(), tuple(opts))
        if key in _CACHE:
            out[name] = _CACHE[key]
        elif opts:
            unsure.append((name, opts))
        else:
            out[name] = None
    if not unsure:
        return out, None
    res = None
    picked: list[str | None] | None = None
    if llm is not None:
        req = LLMRequest(role="nutrition_qa", messages=_prompt([n for n, _ in unsure], [o for _, o in unsure], kb),
                         max_tokens=60 + 12 * len(unsure), temperature=0.0, purpose="food_match")
        try:
            res = await asyncio.wait_for(llm.complete(req), timeout=TIMEOUT_S)
            picked = _parse(res.text, [o for _, o in unsure])
        except Exception:            # noqa: BLE001 - unavailable or slow: the unsure names stay unmatched
            picked = None
    for i, (name, opts) in enumerate(unsure):
        code = picked[i] if picked else None
        out[name] = code
        if picked is not None:
            if len(_CACHE) >= _CACHE_MAX:
                _CACHE.clear()
            _CACHE[(name.lower().strip(), tuple(opts))] = code
    return out, res
