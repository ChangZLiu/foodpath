"""Linking a food mention to FNDDS (spec step 2): one clear match continues, several close matches go back to the person
as a question, no match says the food is not in our data. Nothing is guessed.

FNDDS names a food "Head, variant, variant" ("Rice, white, cooked, NS as to fat"). Foods are grouped by their head; a
mention that names one head is resolved to that head's generic entry (FNDDS codes an unspecified report as "NFS" / "NS
as to ...", so that entry is FNDDS's own reading of a plain "rice", not a guess). Mentions that fit several heads
("chili": chili con carne, vegetarian chili, chili sauce) are ambiguous."""
from __future__ import annotations

import re
from collections import defaultdict

from .text import STOP, mention_tokens, stem, tokens
from .types import FoodLink, QAKnowledge

_GENERIC = {"ns", "as", "to", "nfs", "raw", "cooked", "plain", "regular", "prepared", "made", "from", "with", "or", "and", "fresh", "whole"}
_FUNC = {"and", "or", "with", "of", "in", "on", "from", "a", "the", "to", "as", "ns", "nfs"}
_ODD = {"school", "cafeteria", "diet", "stuffed", "miniature"}    # unusual variants: never the plain reading of a mention
_BABY = re.compile(r"\b(?:baby|toddler|infant)\b", re.I)     # baby foods only when the person says so
MAX_CANDIDATES = 4


def _after_unspecified(desc: str) -> str:
    """The part of a description that names what it is (everything after "NS as to" is left unspecified)."""
    return re.split(r"\bNS as to\b", desc, maxsplit=1)[0]


class FoodIndex:
    def __init__(self, foods: dict):
        self.toks: dict[str, set[str]] = {}
        self.head: dict[str, str] = {}
        self.extra: dict[str, set[str]] = {}
        self.by_token: dict[str, set[str]] = defaultdict(set)
        self.by_head: dict[str, list[str]] = defaultdict(list)
        for code, f in foods.items():
            t = set(tokens(f.desc))
            head = " ".join(tokens(f.desc.split(",")[0]))       # stemmed: "Apple, raw" and "Apples, ..." share a head
            self.toks[code], self.head[code] = t, head
            self.extra[code] = set(tokens(_after_unspecified(f.desc))) - _GENERIC
            self.by_head[head].append(code)
            for w in t:
                self.by_token[w].add(code)
        self.descs = {code: f.desc for code, f in foods.items()}
        self.baby = {code for code, f in foods.items() if _BABY.search(f.desc)}
        # food names a phrased answer could mention (post-check): FNDDS heads, minus words that are not foods there
        self.head_words = {h for h in self.by_head if len(h) >= 3 and len(h.split()) <= 3} - STOP

    def matching(self, toks: list[str], within: set[str] | None = None) -> set[str]:
        if not toks:
            return set()
        sets = [self.by_token.get(t, set()) for t in toks]
        out = set.intersection(*sets) if all(sets) else set()
        if not {"baby", "toddler", "infant"} & set(toks):
            out -= self.baby
        return out & within if within is not None else out

    def generic(self, codes: list[str], want: set[str]) -> str:
        """The group member that adds least to what the person said: fewest extra words, then the NFS / NS entry."""
        return min(codes, key=lambda c: (len(self.extra[c] - want) + 2 * len(self.extra[c] & _ODD), "NS as to" not in self.descs[c] and "NFS" not in self.descs[c],
                                         len(self.descs[c]), c))


def _rank_heads(index: FoodIndex, codes: set[str], want: list[str]) -> list[tuple[float, str]]:
    ws = set(want)
    groups: dict[str, list[str]] = defaultdict(list)
    for c in codes:
        groups[index.head[c]].append(c)
    ranked = []
    for head in groups:
        ht = set(tokens(head)) - _FUNC
        if ht == ws:
            score = 3.0
        elif ht and ht <= ws:
            score = 2.0 + len(ht) / 10
        else:
            noun = [t for t in tokens(head.split(" with ")[0]) if t not in _FUNC]    # "nachos with chili" is nachos
            score = 1.0 + (0.5 if noun and noun[-1] == want[-1] else 0) + (0.3 if noun and noun[0] == want[0] else 0) \
                - len(ht) / 100
        ranked.append((round(score, 3), head))
    ranked.sort(key=lambda x: (-x[0], len(x[1]), x[1]))
    return ranked


def _category_for(kb: QAKnowledge, want: list[str]) -> str | None:
    ws = set(want)
    for cid, cat in kb.categories.items():
        name = set(mention_tokens(cat["name"].split("(")[0]))
        if len(ws) >= 2 and ws <= name and cat["examples"]:
            return cid
    return None


def apply_aliases(mention: str, kb: QAKnowledge) -> list[str]:
    """The mention's tokens with colloquial names replaced by FNDDS wording ("soda" -> soft drink); the replacement's
    words are kept even when they are stopwords elsewhere ("drink")."""
    out = " " + " ".join(mention_tokens(mention)) + " "
    for phrase, real in sorted(kb.food_aliases.items(), key=lambda p: -len(p[0])):
        key = " ".join(mention_tokens(phrase))
        if key:
            out = out.replace(f" {key} ", " " + "_".join(tokens(real)) + " ")
    return [t for w in out.split() for t in w.split("_") if t not in _FUNC]


# words that describe a food but never name one: a match on these alone is no match
DESCRIBING = {stem(w) for w in """high low fresh plain regular diet light lite raw whole sweet sweetened unsweetened hot cold big
small large frozen canned dried cooked baked fried boiled grilled homemade organic fat free reduced extra""".split()}


def unknown_words(mention: str, kb: QAKnowledge) -> list[str]:
    """The mention's words the food data does not have ("peanute", "bloodpressure"): a typo or not a food."""
    return [w for w in apply_aliases(mention, kb) if w not in kb.index.by_token]


def _link(index: FoodIndex, want: list[str], within: set[str] | None = None) -> tuple[str | None, list[tuple[str, float]]]:
    """(resolved code, []) | (None, candidates) | (None, []) when nothing matches."""
    codes = index.matching(want, within)
    if not codes:        # drop describing words the table does not have ("canned chili" -> "chili"), keep the last noun
        # the longest run of known words that names a food, wherever it is ("peanut butter run high" -> peanut butter);
        # never one of describing words only ("high" -> High ball, high-fiber cookie...)
        known = [w for w in want if w in index.by_token]
        runs = [known[i:i + n] for n in range(len(known), 0, -1) for i in range(len(known) - n + 1)]
        known = next((r for r in runs if not all(w in DESCRIBING for w in r) and index.matching(r, within)), [])
        want, codes = known, index.matching(known, within) if known else set()
    if not codes:
        return None, []
    ranked = _rank_heads(index, codes, want)
    in_head = lambda h: [c for c in codes if index.head[c] == h]      # noqa: E731
    top = ranked[0][0]
    if (top >= 2.0 and sum(s == top for s, _ in ranked) == 1) or len(ranked) == 1:
        return index.generic(in_head(ranked[0][1]), set(want)), []
    return None, [(index.generic(in_head(h), set(want)), s) for s, h in ranked[:MAX_CANDIDATES]]


def _spell(want: list[str], index: FoodIndex) -> list[str]:
    """Words the food data does not have, replaced by the one word it has a letter or two away ("peanute" -> "peanut")."""
    from .text import _close
    out = []
    for w in want:
        if w in index.by_token or len(w) < 5:
            out.append(w)
            continue
        most = 2 if len(w) >= 9 else 1
        near = [t for t in index.by_token if abs(len(t) - len(w)) <= most and t[:2] == w[:2] and _close(w, t, most)]
        out.append(near[0] if len(near) == 1 else w)
    return out


def link_food(mention: str, kb: QAKnowledge) -> FoodLink:
    index: FoodIndex = kb.index
    want = _spell(apply_aliases(mention, kb), index)
    if not want:
        return FoodLink(mention)
    resolved, cands = _link(index, want)
    cid = _category_for(kb, want)
    if cid and resolved is None:     # "canned chili", "canned soup": look among that pantry category's foods
        codes = set(kb.categories[cid]["codes"])
        r2, c2 = _link(index, want, codes)
        if r2 or c2:
            resolved, cands = r2, c2
        if resolved is None and set(want) <= set(mention_tokens(kb.categories[cid]["name"].split(" or ")[0])):
            ex = kb.categories[cid]["examples"][:MAX_CANDIDATES]       # the category itself: offer its curated examples
            resolved, cands = (ex[0], []) if len(ex) == 1 else (None, [(c, 1.0) for c in ex])
    return FoodLink(mention, resolved, cands, category=cid)


def pick_candidate(reply: str, candidates: list[dict]) -> str | None:
    """Which offered food a reply chose: its number ("2", "the second"), its name, or the words that set it apart."""
    text = reply.strip().lower()
    ordinals = {"1": 0, "first": 0, "one": 0, "2": 1, "second": 1, "two": 1, "3": 2, "third": 2, "three": 2, "4": 3, "fourth": 3, "four": 3}
    words = re.findall(r"[a-z0-9]+", text)
    if len(words) <= 3:
        for w in words:
            if w in ordinals and ordinals[w] < len(candidates):
                return candidates[ordinals[w]]["id"]
    for c in candidates:
        if text in (c["id"], c["label"].lower()):
            return c["id"]
    want = set(mention_tokens(text))
    if not want:
        return None
    scored = sorted(((len(want & set(tokens(c["label"]))) / len(want), c["id"]) for c in candidates), reverse=True)
    if scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


__all__ = ["FoodIndex", "link_food", "pick_candidate", "apply_aliases", "stem"]
