"""Context graph, deterministic pruning and the verdict (spec steps 4-7).

Edge names follow NGQA's triple vocabulary (has, need, belongs to, match, contradict) so evaluation can compare against
NGQA graphs. Pruning keeps exactly the food -> tag -> condition paths, which is what NG-Router's trained retrieval kept
in the paper's case studies (Appendix D), with no model."""
from __future__ import annotations

from .types import ContextGraph, PrunedGraph, QAKnowledge, Triple, Verdict

OPPOSITE = {"low": "high", "high": "low"}


def opposite(tag: str) -> str:
    level, nutrient = tag.split("_", 1)
    return f"{OPPOSITE[level]}_{nutrient}"


def category_node(name: str) -> str:
    return f"category: {name}"


def build_graph(code: str, conditions: list[str], kb: QAKnowledge, category: str | None = None) -> ContextGraph:
    """The full per-question graph for one linked food and the person's known conditions (counted before pruning).
    `category`: the pantry category the person named, else the food's own."""
    f = kb.foods[code]
    category = category or f.category
    nodes = {"user", f.desc, *f.tags}
    triples = [(f.desc, "belongs to", t) for t in sorted(f.tags)]
    for c in conditions:
        nodes.add(c)
        triples.append(("user", "has", c))
        for t in kb.requirements[c]["requires"]:
            nodes.add(t)
            triples.append((c, "need", t))
            if t in f.tags:
                triples.append((c, "match", t))
            elif opposite(t) in f.tags:
                triples.append((c, "contradict", opposite(t)))
    if category:
        cat = category_node(kb.categories[category]["name"])
        nodes.add(cat)
        triples.append((f.desc, "in category", cat))
    return ContextGraph(food=f.desc, code=code, nodes=nodes, triples=triples, conditions=list(conditions),
                        food_tags=f.tags, category=category)


def _dedupe(edges: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    seen, out = set(), []
    for e in edges:
        if e not in seen:
            seen.add(e)
            out.append(e)
    return out


def prune(graph: ContextGraph, kb: QAKnowledge, mentioned_nodes: list[str] = ()) -> PrunedGraph:
    """The spec's pseudocode: keep user, the food, and each condition with the food tag that matches or contradicts one
    of its required tags; plus any node the person named (a pantry category)."""
    food = graph.food
    keep = {"user", food}
    edges: list[tuple[str, str, str]] = []
    for c in graph.conditions:
        for t in kb.requirements[c]["requires"]:
            if t in graph.food_tags:
                keep |= {c, t}
                edges += [("user", "has", c), (food, "belongs to", t), (c, "match", t)]
            elif opposite(t) in graph.food_tags:
                o = opposite(t)
                keep |= {c, o}
                edges += [("user", "has", c), (food, "belongs to", o), (c, "contradict", o)]
    # FoodPath addition (needs confirming): a condition already on the kept graph keeps its required tags the food does
    # NOT carry, as (condition, need, tag), so "good fit" means every requirement is met. Without it a soft drink is a
    # "good fit for diabetes": its 9.9 g sugar per 100 g is between the marks (no sugar tag) and its carbs are "low".
    for c in [c for c in graph.conditions if c in keep]:
        for t in kb.requirements[c]["requires"]:
            if t not in graph.food_tags and opposite(t) not in graph.food_tags:
                keep.add(t)
                edges.append((c, "need", t))
    for node in mentioned_nodes:
        if node in graph.nodes:
            keep.add(node)
            edges += [e for e in graph.triples if e[0] == food and e[2] == node]
    edges = _dedupe(edges)
    f = kb.foods[graph.code]
    evidence = {}
    for _, rel, t in edges:
        if rel in ("belongs to", "need") and "_" in t and t.split("_", 1)[1] in kb.thresholds:
            level, nutrient = t.split("_", 1)
            th = kb.thresholds[nutrient]
            evidence[t] = (float(f.n[nutrient]), float(th[level]), th["unit"])
    return PrunedGraph(food=food, code=graph.code, triples=[Triple(f"t{i + 1}", *e) for i, e in enumerate(edges)],
                       tag_evidence=evidence, nodes_before=len(graph.nodes), nodes_after=len(keep))


def check_suitability(triples: list[Triple]) -> Verdict:
    """Task 2's verdict rule (the spec's step 6). It lives here because this repository has no Task 2 module yet; anything
    else that needs a verdict must call this, not re-derive it."""
    rels = {t.relation for t in triples}
    if "contradict" in rels and "match" in rels:
        return "mixed"
    if "contradict" in rels:
        return "not_recommended"
    if "match" in rels and "need" not in rels:
        return "good_fit"
    return "no_specific_concern"        # FoodPath: a requirement only partly met is not a good fit


def by_condition(pruned: PrunedGraph) -> dict[str, dict[str, list[str]]]:
    """condition -> {"match": [tags], "contradict": [tags], "need": [unmet tags]} in the kept graph."""
    out: dict[str, dict[str, list[str]]] = {}
    for t in pruned.triples:
        if t.relation in ("match", "contradict", "need"):
            out.setdefault(t.head, {"match": [], "contradict": [], "need": []})[t.relation].append(t.tail)
    return out


# ----- facts for the phrasing call -----
UNIT = {"ug": "mcg"}


def amount(x: float) -> str:
    return f"{x:.0f}" if x >= 10 else f"{x:.1f}".rstrip("0").rstrip(".")


def threshold(x: float) -> str:
    return f"{x:g}"


def tag_phrase(tag: str, ev: tuple[float, float, str], kb: QAKnowledge, only: bool = False, unmet: bool = False) -> str:
    """"480 mg of sodium per 100 g, above the 200 mg high mark" (the amount and the threshold that made the tag), or for
    an unmet requirement "9.9 g of sugar per 100 g, not at or below the 5 g low mark"."""
    level, nutrient = tag.split("_", 1)
    value, th, unit = ev
    unit = UNIT.get(unit, unit)
    mark = f"above the {threshold(th)} {unit} high mark" if level == "high" else f"at or below the {threshold(th)} {unit} low mark"
    if unmet:
        mark = "not " + mark
    what = f"{amount(value)} {unit}" if unit == "kcal" else f"{amount(value)} {unit} of {kb.thresholds[nutrient]['label']}"
    return f"{'only ' if only else ''}{what} per 100 g, {mark}"


def linearize(pruned: PrunedGraph, kb: QAKnowledge) -> list[str]:
    """NGQA-style triples with ids, each kept tag carrying the food's amount and the threshold that produced it."""
    lines = []
    for t in pruned.triples:
        head, tail = t.head, t.tail
        if head in kb.requirements:
            head = kb.requirements[head]["label"]
        if t.relation == "has" and tail in kb.requirements:
            tail = kb.requirements[tail]["label"]
        line = f"{t.id}: ({head}, {t.relation}, {tail})"
        if t.relation in ("belongs to", "need") and tail in pruned.tag_evidence:
            line += f" [{tag_phrase(tail, pruned.tag_evidence[tail], kb, unmet=t.relation == 'need')}]"
        lines.append(line)
    return lines
