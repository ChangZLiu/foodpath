"""Data shapes of the nutrition Q&A module (names from the spec's Interfaces section)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

QuestionType = Literal["suitability", "which_nutrients", "comparison", "general_advice", "out_of_scope"]
Verdict = Literal["good_fit", "not_recommended", "mixed", "no_specific_concern"]


@dataclass(frozen=True)
class Food:
    code: str                  # FNDDS food code
    desc: str                  # FNDDS description, e.g. "Chili con carne, NS as to beans"
    n: dict                    # nutrient amounts per 100 g
    tags: frozenset            # nutrient tags from the thresholds, e.g. {"high_sodium", "low_sugar"}
    category: str | None       # pantry category id (pantry_map.json), when the food maps to one


@dataclass(frozen=True)
class Triple:
    id: str
    head: str
    relation: str              # has | need | belongs to | match | contradict | in category
    tail: str


@dataclass
class FoodLink:
    mention: str
    resolved: str | None = None                                      # FNDDS code
    candidates: list[tuple[str, float]] = field(default_factory=list)  # (FNDDS code, score) when ambiguous
    category: str | None = None                                      # pantry category the person named ("canned soup")
    slot: int = 0                                                    # which mention (0, or 1 in a comparison)


@dataclass
class ContextGraph:
    food: str                                  # food node (FNDDS description)
    code: str
    nodes: set[str]
    triples: list[tuple[str, str, str]]
    conditions: list[str]                      # known requirement ids the person stated
    food_tags: frozenset
    category: str | None = None


@dataclass
class PrunedGraph:
    food: str
    code: str
    triples: list[Triple]
    tag_evidence: dict[str, tuple[float, float, str]]   # tag -> (amount per 100 g, threshold, unit)
    nodes_before: int
    nodes_after: int


@dataclass
class QAResult:
    question_type: QuestionType
    verdict: Verdict | None
    answer: str
    used_template: bool
    unknown_conditions: list[str] = field(default_factory=list)
    needs_clarification: list[FoodLink] = field(default_factory=list)
    foods: list[str] = field(default_factory=list)          # linked FNDDS descriptions, in mention order
    sources: list[dict] = field(default_factory=list)
    llm_calls: int = 0
    nodes_before: int = 0
    nodes_after: int = 0
    intro: bool = False                                     # the opening "I have questions about nutrition"
    needs_condition: bool = False                           # the food is known but no condition was stated: asked for one
    recommend: bool = False                                 # "what should I eat?": answered with lists (recommend.build)
    allergy_alerts: list[str] = field(default_factory=list)  # core/allergy: alerts leading the answer (code-written)
    llm_result: object = None                               # the phrasing call's LLMResult (tokens, for accounting)


@dataclass
class QAKnowledge:
    """Rule fixtures + FNDDS foods, loaded once by adapters/nutrition_files.load_qa()."""
    version: str
    thresholds: dict
    unusable: frozenset
    requirements: dict                  # id -> {"label", "requires", "aliases", ...}
    unknown_terms: dict                 # phrase -> label of a condition the rules cannot advise on
    food_aliases: dict                  # colloquial phrase -> FNDDS wording
    texts: dict
    foods: dict                         # code -> Food
    categories: dict                    # id -> {"name", "codes": [...], "examples": [code, ...]}
    sources: list[dict]
    index: object = None                # link.FoodIndex, built from `foods`
