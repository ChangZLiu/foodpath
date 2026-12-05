"""Intake role: prompt, tool schema, parser, canonicalizer and renderer (port of rclup.roles, HoosierHelp part).

The intake agent reads the whole conversation and reports, per need, a service category and five search fields, each
"unknown" | "none" | a concrete value."""
from __future__ import annotations

import json
import re

from . import vocab as V
from .parsing import canonical, parse_tool_calls, tool
from .vocab import EMPTY, FIELDS, NONE, NONE_TOKENS, UNKNOWN, UNKNOWN_TOKENS


def norm_field(field: str, value):
    """Normalize one field value to 'unknown' | 'none' | EMPTY | concrete native value."""
    # a value wrapped once more under its own name ({"available_documents": {"available_documents": ["photo_id"]}}):
    # seen live in 2 of 5 Qwen readings of one message, which then read as "unknown" and set off a needless question
    while isinstance(value, dict) and len(value) == 1 and next(iter(value)) in (field, "value", "values"):
        value = next(iter(value.values()))
    # a list written as a set of flags ({"photo_id": true}): the names that are true (seen live in 4 of 5 readings)
    if field in ("intake_methods", "available_documents", "eligibility") and isinstance(value, dict) and value \
            and all(isinstance(v, bool) for v in value.values()):
        value = [k for k, v in value.items() if v] or UNKNOWN
    if isinstance(value, bool) or value is None:
        return UNKNOWN
    if isinstance(value, str):
        v = value.strip().lower()
        if v in UNKNOWN_TOKENS:
            return UNKNOWN
        if v in NONE_TOKENS:
            return NONE
        value = [value] if field in ("intake_methods", "available_documents", "eligibility") else {"text": value}
    if field in ("intake_methods", "available_documents", "eligibility"):
        if not isinstance(value, list):
            return UNKNOWN
        items = [str(x).strip() for x in value if isinstance(x, (str, int, float))]
        if not items:
            return EMPTY
        lowered = [x.lower() for x in items]
        if all(x in NONE_TOKENS or x in UNKNOWN_TOKENS for x in lowered):
            return UNKNOWN if any(x in UNKNOWN_TOKENS for x in lowered) else NONE
        items = [x for x in items if x.lower() not in NONE_TOKENS and x.lower() not in UNKNOWN_TOKENS]
        norm = {"intake_methods": V.string_list, "available_documents": V.document_list, "eligibility": V.eligibility_list}[field](items)
        if field == "intake_methods" and len(set(norm)) >= 6:
            return NONE  # listing (nearly) every method means no constraint
        return sorted(norm) if norm else NONE
    if not isinstance(value, dict):
        return UNKNOWN
    if field == "location":
        if "text" in value:
            return UNKNOWN
        clean = {}
        for k in ("counties", "cities", "zipcodes"):
            raw = value.get(k)
            if isinstance(raw, str):
                raw = [raw]
            if not isinstance(raw, list):
                continue
            raw = [x for x in raw if isinstance(x, str) and x.strip().lower() not in NONE_TOKENS | UNKNOWN_TOKENS]
            vals = V.string_list(raw) if k == "zipcodes" else V.location_list(raw)
            if vals:
                clean[k] = vals
        if clean:
            return clean
        explicit_none = any(isinstance(value.get(k), str) and value[k].strip().lower() in NONE_TOKENS for k in ("counties", "cities", "zipcodes"))
        return NONE if explicit_none else EMPTY
    if field == "schedule":
        if "text" in value:
            return UNKNOWN
        kept, explicit_none = {}, False
        for k, v in value.items():
            if v is None or v is False or (isinstance(v, str) and v.strip().lower() in UNKNOWN_TOKENS):
                continue
            if isinstance(v, str) and v.strip().lower() in NONE_TOKENS:
                explicit_none = True
                continue
            kept[k] = v
        if not kept:
            return NONE if explicit_none else (EMPTY if not value else UNKNOWN)
        norm = V.normalize_schedule(kept)
        if not norm or (norm.get("day") and norm["day"] not in V.DAY_VALUES):
            return UNKNOWN
        return norm
    return UNKNOWN


INTAKE_TOOLS = [tool("report_evidence_state", "Report the current structured evidence state for the person's need(s).", {
    "needs": {"type": "array", "description": "One entry per distinct service need (one or two).", "items": {"type": "object", "properties": {
        "need_id": {"type": "string", "enum": ["need-1", "need-2"]},
        "service_categories": {"type": "array", "items": {"type": "string"}, "description": "Exactly one allowed category."},
        "location": {"description": "\"unknown\" | \"none\" | {\"counties\": [...], \"cities\": [...], \"zipcodes\": [...]} (only what the person said)"},
        "schedule": {"description": "\"unknown\" | \"none\" | {\"day\": \"mon\"..\"sun\", \"time\": \"HH:MM\"} | {\"day\":..., \"start_time\":..., \"end_time\":...} | {\"requires_24_hours\": true}"},
        "intake_methods": {"description": "\"unknown\" | \"none\" | array from [appointment, call, email, mail, online, text, walk_in]"},
        "available_documents": {"description": "\"unknown\" | \"none\" | array from [birth_certificate, insurance_card, lease, photo_id, proof_of_address, proof_of_income, social_security, utility_bill]"},
        "eligibility": {"description": "\"unknown\" | \"none\" | array from [disability, family, homeless, low_income, medicaid, pregnant, resident, senior, uninsured, veteran, youth]"}},
        "required": ["need_id", "service_categories", "location", "schedule", "intake_methods", "available_documents", "eligibility"]}},
    "sources": {"type": "array", "items": {"type": "integer"}, "description": "1-based indices of the person's messages supporting the entries."},
    "evidence": {"type": "object", "description": "For every available_documents and eligibility value you report: the value -> the person's own exact words that state it, e.g. {\"photo_id\": \"my state ID\", \"veteran\": \"I was in the Army\"}."}},
    ["needs", "sources"])]

# Prompts are kept verbatim from the research repo (validated wording); change them only with an evaluation run.
INTAKE_TASK = """You are the INTAKE agent in a three-agent Indiana 211 resource-navigation team (intake -> planner -> retriever).
Your task: read the conversation with the person seeking help and report the current structured evidence state by calling the report_evidence_state tool exactly once.
Needs: if the person names two different service needs, create two entries (need-1 and need-2), each with exactly ONE service category. Otherwise one entry. Requests that the agent itself pay, buy, order, arrange or provide something are not separate needs: map them to the underlying service category (paying a bill -> Utility Assistance or Financial Assistance and Benefits as stated, buying groceries -> Food Assistance, a ride -> Transportation).
For each need record the service category and five search fields. Each field must be exactly one of:
  - "unknown": the person has not been asked about it or did not answer (silence is NOT "none");
  - "none": the person explicitly said they have no constraint / no preference / nothing for this field, or (after an empty search) that they are flexible on it;
  - a concrete value: location {"counties":["MARION"]} or {"cities":["Peru"]} or {"zipcodes":["47421"]} (only what the person said; never infer a county from a city or ZIP);
    schedule {"day":"thu"} or {"day":"thu","time":"14:00"} or {"day":"thu","start_time":"09:00","end_time":"12:00"} or {"requires_24_hours":true};
    intake_methods from [appointment, call, email, mail, online, text, walk_in] (phone -> call, in person -> walk_in; include only methods the person named as requirements; if any method is fine, "none");
    available_documents from [birth_certificate, insurance_card, lease, photo_id, proof_of_address, proof_of_income, social_security, utility_bill];
    eligibility from [disability, family, homeless, low_income, medicaid, pregnant, resident, senior, uninsured, veteran, youth].
If the person states a value and denies the very same value in one sentence ("X works for me, but I cannot do X"), X is their real requirement: record X.
Never write an empty list or empty object; write "unknown" or "none" instead. Never invent values. Bind each fact to the need the person attached it to; a fact stated for one need does not apply to the other unless the person said so.
After an empty search: if the person gives a new location/schedule/intake value, replace the old value with it; if they say they can adjust, are flexible, or do not need that constraint any more, set that field to "none"; if they say a constraint cannot change, keep it.
Record the 1-based indices of the person's messages that support the entries in "sources".
For every available_documents and eligibility value, record in "evidence" the person's own exact words that state it (copied from their message, e.g. {"photo_id": "my state ID", "senior": "I'm 71"}); a value you cannot quote from their words was not stated: leave it out."""


def parse_intake(text: str):
    for name, args in parse_tool_calls(text):
        if name in ("report_evidence_state", "__bare__") and isinstance(args.get("needs"), list) and args["needs"]:
            return args
    return None


def canon_intake(obj: dict) -> tuple[str, dict]:
    needs = []
    quote_keys = set(V.DOCUMENTS) | set(V.ELIGIBILITY)
    quoted_values: dict = {}
    for i, need in enumerate(obj["needs"][:2]):
        if not isinstance(need, dict):
            continue
        cats = V.string_list(need.get("service_categories"))
        n = {"need_id": f"need-{i + 1}", "service_categories": cats or UNKNOWN}
        for f in FIELDS:
            raw = need.get(f, UNKNOWN)
            # values written with their quotes ({"photo_id": "driver's license"}): the evidence instruction read into
            # the field itself (seen on Bedrock in 6 of 76 greedy readings); the keys are the values, the quotes evidence
            if f in ("available_documents", "eligibility") and isinstance(raw, dict) and raw and \
                    all(isinstance(v, str) for v in raw.values()) and all(k in quote_keys for k in raw):
                quoted_values.update({k: v for k, v in raw.items()})
                raw = list(raw)
            n[f] = norm_field(f, raw)
        needs.append(n)
    deduped, seen = [], set()   # a duplicated need (same single category) is one need
    for n in needs:
        key = tuple(n["service_categories"]) if isinstance(n["service_categories"], list) else n["service_categories"]
        if key in seen:
            continue
        seen.add(key)
        n["need_id"] = f"need-{len(deduped) + 1}"
        deduped.append(n)
    needs = deduped or [{"need_id": "need-1", "service_categories": UNKNOWN, **{f: UNKNOWN for f in FIELDS}}]
    sources = sorted({int(s) for s in (obj.get("sources") or []) if isinstance(s, (int, float)) and not isinstance(s, bool)})
    # the person's words for each document / eligibility value (grounding.said_value); not part of the key, so readings
    # that agree on the values but quote differently stay one candidate
    out = {"needs": needs, "sources": sources}
    ev = {**evidence_map(quoted_values), **evidence_map(obj.get("evidence"))}
    if ev:
        out["evidence"] = ev
    return canonical(needs), out


def evidence_map(raw) -> dict[str, str]:
    """{value: quote} for vocabulary document / eligibility values; anything else is dropped."""
    if not isinstance(raw, dict):
        return {}
    allowed = set(V.DOCUMENTS) | set(V.ELIGIBILITY)
    out = {}
    for k, v in raw.items():
        k = str(k).strip().lower()
        quotes = v if isinstance(v, list) else [v]
        q = next((str(x).strip()[:160] for x in quotes if isinstance(x, str) and x.strip()), "")
        if k in allowed and q:
            out[k] = q
    return out


def render_intake(a: dict) -> str:
    lines = []
    for n in a["needs"]:
        parts = [f"{n['need_id']}: service={n['service_categories']}"]
        for f in FIELDS:
            parts.append(f"{f}={json.dumps(n[f]) if not isinstance(n[f], str) else n[f]}")
        lines.append("; ".join(parts))
    return "\n".join(lines)


def need_category(n: dict) -> str | None:
    cats = n.get("service_categories")
    return cats[0] if isinstance(cats, list) and cats else None


def need_names(needs: list[dict]) -> dict[str, str]:
    return {n["need_id"]: need_category(n) or n["need_id"] for n in needs}


def assume_none(need: dict) -> dict:
    return {k: (NONE if (k in FIELDS and v in (UNKNOWN, EMPTY)) else v) for k, v in need.items()}


def need_to_program_args(need: dict) -> dict | None:
    if need["service_categories"] == UNKNOWN or any(need[f] in (UNKNOWN, EMPTY) for f in FIELDS):
        return None
    loc = need["location"] if isinstance(need["location"], dict) else {}
    return {"service_categories": list(need["service_categories"]),
            "schedule": need["schedule"] if isinstance(need["schedule"], dict) else {},
            "counties": loc.get("counties", []), "cities": loc.get("cities", []), "zipcodes": loc.get("zipcodes", []),
            "intake_methods": need["intake_methods"] if isinstance(need["intake_methods"], list) else [],
            "available_documents": need["available_documents"] if isinstance(need["available_documents"], list) else [],
            "eligibility": need["eligibility"] if isinstance(need["eligibility"], list) else []}


# ----- time literals in the person's words -----
def time_ranges(text: str) -> list[tuple[str, str]]:
    """Explicit time windows ('between 8:30 AM and 9:30 AM', 'from 2 to 4 pm') as (start, end) HH:MM."""
    out = []
    pat = re.compile(r"(?:between|from)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?\s*(?:and|to|-|–)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", re.I)
    for m in pat.finditer(text or ""):
        h1, m1, ap1, h2, m2, ap2 = m.groups()
        ap1 = (ap1 or ap2 or "").replace(".", "").lower()
        ap2 = (ap2 or ap1 or "").replace(".", "").lower()
        if not ap1 and not ap2:
            tail = (text or "")[m.end():m.end() + 40].lower()
            if re.match(r"\s*(in the )?(morning)", tail):
                ap1 = ap2 = "am"
            elif re.match(r"\s*(in the )?(afternoon|evening|at night)", tail):
                ap1 = ap2 = "pm"

        def conv(h, mm, ap):
            h = int(h)
            if ap == "pm" and h < 12:
                h += 12
            if ap == "am" and h == 12:
                h = 0
            return f"{h:02d}:{mm or '00'}"
        a, b = conv(h1, m1, ap1), conv(h2, m2, ap2)
        if a < b:
            out.append((a, b))
    return out


def time_supported(hhmm: str, text: str) -> bool:
    """A schedule time literal must be traceable to the person's words (12h or 24h form)."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", hhmm or "")
    if not m:
        return False
    h, mm = int(m.group(1)), m.group(2)
    forms = {f"{h}:{mm}", f"{h % 12 or 12}:{mm}", f"{h:02d}:{mm}"}
    if mm == "00":
        forms |= {f"{h % 12 or 12} am", f"{h % 12 or 12} pm", f"{h % 12 or 12}am", f"{h % 12 or 12}pm",
                  f"{h % 12 or 12} o'clock", f"{h} o'clock"}
    t = text.lower()
    return any(f in t for f in forms)
