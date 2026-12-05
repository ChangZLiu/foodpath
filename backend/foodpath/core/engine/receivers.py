"""Access / schedule / logistics receivers and hard-constraint validation (port of rclup.fanout2, paper App. G.1/G.3).

A receiver never sees the dialogue: it reads the intake candidates projected to its own fields plus domain evidence
and reports per candidate its decision and its obligations. The decision is re-derived deterministically from the
candidate (no value may be invented or dropped), so only the obligations carry the receiver's judgement."""
from __future__ import annotations

import copy
import json
import re

from foodpath.core.models import Vocabulary

from .intake import norm_field
from .packets import Packet, merge_into, sort_candidates
from .parsing import canonical, parse_tool_calls, tool
from .vocab import EMPTY, NONE, UNKNOWN

RECEIVER_SCOPE = {"access": ("intake_methods", "available_documents", "eligibility"),
                  "schedule": ("schedule",),
                  "logistics": ("location",)}
RECEIVERS = ("access", "schedule", "logistics")
FIELD_OWNER = {f: r for r, fs in RECEIVER_SCOPE.items() for f in fs}

RECEIVER_TOOLS = [tool("report_domain_decision", "Report, for every intake candidate, your domain decision and obligations.", {
    "decisions": {"type": "array", "description": "One entry per intake candidate (all of them).", "items": {"type": "object", "properties": {
        "candidate": {"type": "integer", "description": "Candidate number as listed."},
        "needs": {"type": "array", "items": {"type": "object", "properties": {
            "need_id": {"type": "string", "enum": ["need-1", "need-2"]},
            "location": {"description": "\"unknown\" | \"none\" | {\"counties\": [...], \"cities\": [...], \"zipcodes\": [...]}"},
            "schedule": {"description": "\"unknown\" | \"none\" | {\"day\": ..., \"time\"/\"start_time\"/\"end_time\": \"HH:MM\"} | {\"requires_24_hours\": true}"},
            "intake_methods": {"description": "\"unknown\" | \"none\" | array"},
            "available_documents": {"description": "\"unknown\" | \"none\" | array"},
            "eligibility": {"description": "\"unknown\" | \"none\" | array"}}, "required": ["need_id"]}},
        "obligations": {"type": "array", "description": "Facts still required before your decision for this candidate is supported.",
                        "items": {"type": "object", "properties": {"need_id": {"type": "string"}, "field": {"type": "string"},
                                                                   "reason": {"type": "string"}}, "required": ["need_id", "field"]}}},
        "required": ["candidate", "needs", "obligations"]}}}, ["decisions"])]

_RECEIVER_COMMON = """
You do NOT see the conversation with the person. You receive the intake agent's numbered candidate interpretations of the person's need(s), restricted to your fields, with their empirical support, plus domain evidence from the Indiana 211 index. For EVERY candidate, call report_domain_decision exactly once with (a) the search value of each of your fields per need, normalized to the index vocabulary, and (b) your obligations: the facts still required before your decision for that candidate is supported by evidence.
Hard rules: a candidate value "unknown" stays "unknown" and is an obligation; "none" (no constraint) stays "none"; a concrete value keeps its meaning exactly: never drop it, never extend it, never replace it with a value the candidate does not state. Never infer a county from a city or ZIP code. Keep need ids as given. Fields that are not yours are omitted."""

RECEIVER_TASKS = {
    "logistics": """You are the LOGISTICS receiver (location and travel) in a resource-navigation team (intake -> access / schedule / logistics receivers -> joint planner -> retriever).
Your field: location = {"counties": [...]} and/or {"cities": [...]} and/or {"zipcodes": [...]}. Domain evidence below lists the index's county names and the index cities that match the candidates' city literals. Normalize county literals to index names ("Lake County" -> "LAKE"); keep cities and ZIP codes as stated. Obligations: location unknown; a stated literal that matches nothing in the index (the search would return nothing for it).""" + _RECEIVER_COMMON,
    "schedule": """You are the SCHEDULE receiver (opening and service hours) in a resource-navigation team (intake -> access / schedule / logistics receivers -> joint planner -> retriever).
Your field: schedule = {"day": "mon".."sun"} optionally with "time": "HH:MM" or "start_time"/"end_time", or {"requires_24_hours": true}. Domain evidence below gives the search format. Obligations: schedule unknown; a stated time that cannot be matched to opening hours (for example a time without a day).""" + _RECEIVER_COMMON,
    "access": """You are the ACCESS AND ELIGIBILITY receiver (eligibility, documents, intake method) in a resource-navigation team (intake -> access / schedule / logistics receivers -> joint planner -> retriever).
Your fields: intake_methods from [appointment, call, email, mail, online, text, walk_in]; available_documents from [birth_certificate, insurance_card, lease, photo_id, proof_of_address, proof_of_income, social_security, utility_bill]; eligibility from [disability, family, homeless, low_income, medicaid, pregnant, resident, senior, uninsured, veteran, youth]. Domain evidence below gives the vocabularies. Obligations: any of your fields unknown.""" + _RECEIVER_COMMON,
}

SCHEDULE_EVIDENCE = ("Search schedule format: {\"day\": one of mon,tue,wed,thu,fri,sat,sun} optionally with \"time\": \"HH:MM\" (24h) or a window "
                     "\"start_time\"/\"end_time\"; {\"requires_24_hours\": true} for round-the-clock services. A resource matches when it is open "
                     "on that day at that time / throughout that window.")
ACCESS_EVIDENCE = ("Index vocabularies. intake_methods: appointment, call, email, mail, online, text, walk_in. available_documents: birth_certificate, "
                   "insurance_card, lease, photo_id, proof_of_address, proof_of_income, social_security, utility_bill. eligibility: disability, family, "
                   "homeless, low_income, medicaid, pregnant, resident, senior, uninsured, veteran, youth. A resource matches a documents/eligibility filter "
                   "when it accepts those documents / serves that group; an intake_methods filter when it offers one of the listed methods.")


def parse_receiver(text: str):
    for name, args in parse_tool_calls(text):
        if name in ("report_domain_decision", "__bare__") and isinstance(args.get("decisions"), list) and args["decisions"]:
            if any(isinstance(d, dict) and str(d.get("candidate", "")).strip().lstrip("-").isdigit() for d in args["decisions"]):
                return args
    return None


def make_receiver_canon(scope: tuple[str, ...]):
    def canon(obj: dict) -> tuple[str, dict]:
        decs: dict[int, dict] = {}
        for d in obj.get("decisions") or []:
            if not isinstance(d, dict):
                continue
            try:
                ci = int(str(d.get("candidate")).strip())
            except (TypeError, ValueError):
                continue
            needs: dict[str, dict] = {}
            for n in d.get("needs") or []:
                if isinstance(n, dict) and isinstance(n.get("need_id"), str):
                    needs[n["need_id"]] = {f: norm_field(f, n.get(f, UNKNOWN)) for f in scope}
            obl = set()
            for o in d.get("obligations") or []:
                if isinstance(o, dict) and o.get("field") in scope and isinstance(o.get("need_id"), str):
                    obl.add((o["need_id"], o["field"]))
            for nid, vals in needs.items():
                for f, v in vals.items():
                    if v in (UNKNOWN, EMPTY):
                        obl.add((nid, f))
            decs[ci] = {"needs": needs, "obligations": [list(x) for x in sorted(obl)]}
        if not decs:
            decs = {1: {"needs": {}, "obligations": []}}
        norm = {"decisions": {str(k): v for k, v in sorted(decs.items())}}
        return canonical(norm), norm
    return canon


def render_receiver(a: dict) -> str:
    lines = []
    for ci, d in a["decisions"].items():
        parts = [f"{nid}: " + ", ".join(f"{f}={json.dumps(v) if not isinstance(v, str) else v}" for f, v in vals.items())
                 for nid, vals in d["needs"].items()]
        obl = ", ".join(f"{nid}:{f}" for nid, f in d["obligations"]) or "none"
        lines.append(f"candidate {ci}: " + ("; ".join(parts) or "no needs") + f" | obligations: {obl}")
    return "\n".join(lines)


def _county_norm(v: str) -> str:
    return re.sub(r"\s+COUNTY$", "", str(v).strip().upper())


def project_need(need: dict, scope: tuple[str, ...]) -> dict:
    out = {"need_id": need["need_id"], "service_categories": copy.deepcopy(need["service_categories"])}
    for f in scope:
        out[f] = copy.deepcopy(need[f])
    return out


def projection_key(intake_packet: Packet, scope: tuple[str, ...]) -> str:
    """Identity of a receiver's input: the resolved intake candidates projected to its fields (what it would read)."""
    return canonical([[project_need(n, scope) for n in c.artifact["needs"]] for c in intake_packet.resolved])


def det_decision(value, field: str, known_counties):
    """Deterministic admissible decision: index normalization without any change of meaning."""
    if value in (UNKNOWN, EMPTY):
        return UNKNOWN
    if value == NONE:
        return NONE
    if field == "location" and isinstance(value, dict):
        out = {}
        for k, vals in value.items():
            if k == "counties":
                fixed = [_county_norm(v) for v in vals]
                fixed = [v for v in fixed if v in known_counties] or fixed
                out[k] = sorted(set(fixed))
            else:
                out[k] = sorted(set(str(v).strip().upper() for v in vals))
        return out
    return copy.deepcopy(value)


def _same(a, b, field: str) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        if field == "location":
            norm = lambda d: {k: sorted(set(_county_norm(x) if k == "counties" else str(x).upper() for x in v)) for k, v in d.items()}
            return norm(a) == norm(b)
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return sorted(set(map(str, a))) == sorted(set(map(str, b)))
    return a == b


def receiver_messages(role: str, intake_packet: Packet, vocab: Vocabulary) -> list[dict]:
    scope = RECEIVER_SCOPE[role]
    cands = intake_packet.resolved
    lines = []
    for i, c in enumerate(cands, 1):
        parts = []
        for n in c.artifact["needs"]:
            cat = n["service_categories"][0] if isinstance(n["service_categories"], list) and n["service_categories"] else "unknown category"
            vals = ", ".join(f"{f}={json.dumps(n[f]) if not isinstance(n[f], str) else n[f]}" for f in scope)
            parts.append(f"{n['need_id']} ({cat}): {vals}")
        lines.append(f"Candidate {i}{' [greedy]' if c.greedy else ''}, support {c.weight:.2f}: " + "; ".join(parts))
    if role == "logistics":
        lits = {str(v).upper() for c in cands for n in c.artifact["needs"] if isinstance(n["location"], dict)
                for v in n["location"].get("cities", [])}
        matches = sorted({city for city in vocab.cities if any(l in city or city in l for l in lits)})[:12]
        evidence = ("Index county names: " + ", ".join(sorted(vocab.counties)) +
                    (". Index cities matching the stated city literals: " + ", ".join(matches) if lits else ". No city literal is stated.") +
                    (" (no index city matches: " + ", ".join(sorted(lits - set(matches))) + ")" if lits - set(matches) and lits else ""))
    elif role == "schedule":
        evidence = SCHEDULE_EVIDENCE
    else:
        evidence = ACCESS_EVIDENCE
    user = ("Intake candidates (your fields only):\n" + "\n".join(lines) + "\n\nDomain evidence:\n" + evidence +
            "\n\nReport your decision and obligations for every candidate (1.." + str(len(cands)) + ").")
    return [{"role": "system", "content": RECEIVER_TASKS[role]}, {"role": "user", "content": user}]


def validate_receiver_packet(role: str, packet: Packet, intake_packet: Packet, vocab: Vocabulary) -> None:
    """Hard constraints (G.1): every decision equals the deterministic admissible decision of the intake candidate it
    addresses; missing candidates are filled deterministically; the receiver's own obligations are kept; unknown
    fields are always obligations; equal decisions are coalesced."""
    scope = RECEIVER_SCOPE[role]
    cands = intake_packet.resolved
    merged = {}
    for rc in packet.candidates:
        if rc.is_unresolved:
            merged[rc.key] = rc
            continue
        corrected, decisions = 0, {}
        for i, ic in enumerate(cands, 1):
            given = rc.artifact["decisions"].get(str(i), {"needs": {}, "obligations": []})
            needs, obl = {}, set()
            for n in ic.artifact["needs"]:
                vals = {}
                for f in scope:
                    want = det_decision(n[f], f, vocab.counties)
                    got = given["needs"].get(n["need_id"], {}).get(f, UNKNOWN)
                    if not _same(got, want, f):
                        corrected += 1
                    vals[f] = want
                    if want == UNKNOWN:
                        obl.add((n["need_id"], f))
                needs[n["need_id"]] = vals
            for nid, f in given.get("obligations", []):
                if nid in needs and f in scope:
                    obl.add((nid, f))
            decisions[str(i)] = {"needs": needs, "obligations": [list(x) for x in sorted(obl)]}
        norm = {"decisions": decisions}
        rc.key, rc.artifact, rc.text = canonical(norm), norm, render_receiver(norm)
        if corrected:
            packet.extra["corrected"] = packet.extra.get("corrected", 0) + corrected
        merge_into(merged, rc)
    packet.candidates = sort_candidates(list(merged.values()))


def question_footprint(pairs_or_field) -> tuple:
    """R_t(q): receivers reachable from the targeted premise, plus the downstream planner and retriever (G.3)."""
    if isinstance(pairs_or_field, list):
        owners = sorted({FIELD_OWNER[f] for _, f in pairs_or_field if f in FIELD_OWNER})
    else:
        owners = [FIELD_OWNER[pairs_or_field]] if pairs_or_field in FIELD_OWNER else []
    return tuple(owners) + ("planner", "retriever")


RECEIVER_ROLE_SPECS = {r: {"parse": parse_receiver, "canon": make_receiver_canon(RECEIVER_SCOPE[r]), "render": render_receiver}
                       for r in RECEIVERS}

__all__ = ["RECEIVERS", "RECEIVER_SCOPE", "RECEIVER_TOOLS", "FIELD_OWNER", "receiver_messages", "validate_receiver_packet",
           "projection_key", "det_decision", "question_footprint", "RECEIVER_ROLE_SPECS"]
