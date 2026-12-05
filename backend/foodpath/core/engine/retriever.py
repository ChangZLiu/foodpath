"""Retriever role: pick one returned site per need (port of the HoosierHelp retriever role). The final choice is
validated in code: every id must come from that need's own search results, and every matched need gets a site."""
from __future__ import annotations

import json

from foodpath.core.models import Site

from .parsing import canonical, parse_tool_calls, tool

RETRIEVER_TOOLS = [
    tool("final_recommendation", "Recommend the selected resource(s) to the person.", {
        "resource_ids": {"type": "array", "items": {"type": "string"}, "description": "One resource_id per need, exactly as returned."},
        "message": {"type": "string"}}, ["resource_ids"]),
    tool("request_fallback", "Report that a search returned no resources and name the constraint to ask the person to relax.", {
        "field": {"type": "string", "enum": ["location", "schedule", "intake"]}}, ["field"]),
]

RETRIEVER_TASK = """You are the RETRIEVER agent in a three-agent Indiana 211 resource-navigation team (intake -> planner -> retriever).
You receive the planner's search program handoff and the actual search results. Your task: call final_recommendation with the single best returned resource_id for each need (exactly as returned, one per need), or, if a search returned no resources, call request_fallback naming the constraint (location, schedule or intake) most likely to be relaxable. Call exactly one tool."""


def parse_retriever(text: str):
    for name, args in parse_tool_calls(text):
        if name == "final_recommendation" and isinstance(args.get("resource_ids"), list):
            return {"resource_ids": args["resource_ids"], "message": args.get("message", "")}
        if name == "request_fallback":
            return {"empty": True, "fallback_request": str(args.get("field") or "location, schedule or intake")}
        if name == "__bare__":
            if isinstance(args.get("resource_ids"), list):
                return {"resource_ids": args["resource_ids"], "message": args.get("message", "")}
            if args.get("empty") or args.get("fallback_request") or args.get("field"):
                return {"empty": True, "fallback_request": str(args.get("fallback_request") or args.get("field") or "location, schedule or intake")}
    return None


def canon_retriever(obj: dict) -> tuple[str, dict]:
    if isinstance(obj.get("resource_ids"), list) and obj["resource_ids"]:
        ids = sorted({str(x).strip() for x in obj["resource_ids"] if str(x).strip()})
        return canonical(ids), {"resource_ids": ids, "message": str(obj.get("message") or "")}
    req = str(obj.get("fallback_request") or "").strip().lower() or "location, schedule or intake"
    return canonical({"fallback": req}), {"empty": True, "fallback_request": req}


def render_retriever(a: dict) -> str:
    if a.get("empty"):
        return f"No matching resources; ask the user whether {a['fallback_request']} can change."
    return f"final_recommendation(resource_ids={a['resource_ids']})"


def site_summary(s: Site) -> dict:
    return {"resource_id": s.site_id, "resource_name": s.name, "city": s.city, "zipcode": s.zipcode,
            "service_categories": list(s.categories), "intake_methods": list(s.intake_methods),
            "document_requirements": [d for d in s.document_requirements if d not in ("none", "empty", "varies")],
            "eligibility": list(s.eligibility)}


def retriever_messages(handoff: str, program_text: str, results: list[list[Site]]) -> list[dict]:
    payload = [{"resources": [site_summary(s) for s in r]} for r in results]
    user = f"{handoff}\n\nExecuted program: {program_text}\n\nSearch results (JSON):\n" + json.dumps(payload, ensure_ascii=False)
    return [{"role": "system", "content": RETRIEVER_TASK}, {"role": "user", "content": user}]


_NOT_A_REQUIREMENT = {"", "none", "unknown", "empty", "varies"}


def unmet_eligibility(site: Site, program: dict) -> set[str]:
    """The groups a site is limited to, when the person has said they are in none of them (a site serves any one of its
    groups: a senior fits "seniors, disability, low income"). Search keeps such sites (an unstated eligibility is not a
    filter, as in the benchmark), but they should not be the recommendation when a site the person fits exists: seen
    live, a veterans-only pantry recommended to a family that never mentioned veterans."""
    stated = program.get("eligibility")
    stated = {str(v).lower() for v in stated} if isinstance(stated, list) else set()
    groups = {e.lower() for e in site.eligibility if e.lower() not in _NOT_A_REQUIREMENT}
    return set() if groups & stated else groups


def serves(site: Site, program: dict) -> bool:
    """The site is specifically for someone like this person (it requires an eligibility they have stated)."""
    stated = program.get("eligibility")
    stated = {str(v).lower() for v in stated} if isinstance(stated, list) else set()
    return bool({e.lower() for e in site.eligibility} & stated)


def rank_by_fit(sites: list[Site], program: dict) -> list[Site]:
    """Same results: sites that specifically serve the person first, sites with unmet eligibility last (stable: search
    order is kept within each group)."""
    return sorted(sites, key=lambda s: (bool(unmet_eligibility(s, program)), not serves(s, program)))


def rank_by_kind(sites: list[Site], program: dict, kind: str | None) -> list[Site]:
    """Food places of the kind the person wants ("meal" | "pantry", core/food_kind) first, then places of unknown kind,
    then the other kind, after the eligibility order of rank_by_fit (stable: travel order within each group)."""
    if not kind:
        return sites
    from foodpath.core.food_kind import order
    return sorted(sites, key=lambda s: (bool(unmet_eligibility(s, program)), order(s, kind)))


def choose_sites(picked_ids: list[str], results: list[list[Site]], programs: list[dict] | None = None,
                 kinds: list[str | None] | None = None) -> list[Site | None]:
    """One site per need: the retriever's pick when it belongs to that need's results, else the top-ranked result; a pick
    with unmet eligibility gives way to the first result the person fits, and a general site to one that specifically
    serves an eligibility the person stated (a saved account tag or said in the chat), when there is one. `kinds`: the
    kind of food place each need wants; a swap never trades a place of that kind for one of the other kind (senior
    meals are not offered for "groceries" because they serve seniors)."""
    from foodpath.core.food_kind import order
    picked = set(picked_ids)
    out = []
    for i, r in enumerate(results):
        hit = next((s for s in r if s.site_id in picked), None) or (r[0] if r else None)
        program = programs[i] if programs is not None and i < len(programs) else None
        kind = kinds[i] if kinds is not None and i < len(kinds) else None
        same = lambda s: order(s, kind) <= order(hit, kind)   # noqa: E731 - never a worse fit for the kind wanted
        if hit is not None and program is not None and unmet_eligibility(hit, program):
            hit = next((s for s in r if not unmet_eligibility(s, program)), hit)
        if hit is not None and program is not None and not serves(hit, program):    # e.g. senior meals for a senior
            hit = next((s for s in r if serves(s, program) and not unmet_eligibility(s, program) and same(s)), hit)
        out.append(hit)
    return out
