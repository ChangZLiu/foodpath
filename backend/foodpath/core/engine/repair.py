"""Repair after an empty search: counterfactual relaxation diagnosis (G.4), the fallback question, interpretation of
the person's reply as per-need field overrides, and their deterministic application to every interpretation
(port of fanout2.diagnose_relaxation and HoosierWorkflow.fallback_round / resolve_fallback_reply / apply_overrides)."""
from __future__ import annotations

import copy
import itertools
import re

from foodpath.core.config import EngineConfig
from foodpath.core.models import SearchProgram, Vocabulary
from foodpath.ports import SiteRepository

from .grounding import VALUE_LITERALS, recover_location
from .intake import canon_intake, norm_field, render_intake, time_ranges, time_supported
from .packets import Packet, merge_into, sort_candidates
from .parsing import parse_json_object
from .vocab import EMPTY, FIELD_LABEL, NONE, UNKNOWN

RELAXATION_ORDER = ("schedule_time", "schedule", "location", "intake", "documents", "eligibility")
FIELD_WORD = {"location": "location", "schedule": "schedule", "intake": "intake method", "documents": "available documents",
              "eligibility": "eligibility"}
FIELD_KEY = {"intake": "intake_methods", "documents": "available_documents"}   # diagnosis word -> intake field
FALLBACK_FIELDS = ("location", "schedule", "intake_methods", "available_documents", "eligibility")


def _count(sites: SiteRepository, args: dict, limit: int) -> int:
    return len(sites.search(SearchProgram.from_args(args), limit=limit))


def _apply_rung(prog: dict, rung: str) -> dict:
    a = copy.deepcopy(prog)
    if rung == "schedule_time":
        a["schedule"] = {k: v for k, v in (a.get("schedule") or {}).items() if k == "day"}
    elif rung == "schedule":
        a["schedule"] = {}
    elif rung == "location":
        a["counties"], a["cities"], a["zipcodes"] = [], [], []
    elif rung == "intake":
        a["intake_methods"] = []
    elif rung == "documents":
        a["available_documents"] = []
        a.pop("no_documents", None)
    elif rung == "eligibility":
        a["eligibility"] = []
    return a


def _applicable(prog: dict, rung: str) -> bool:
    sch = prog.get("schedule") or {}
    if rung == "schedule_time":
        return bool(sch) and any(k in sch for k in ("time", "start_time", "end_time"))
    if rung == "schedule":
        return bool(sch)
    if rung == "location":
        return bool(prog.get("counties") or prog.get("cities") or prog.get("zipcodes"))
    if rung == "intake":
        return bool(prog.get("intake_methods"))
    if rung == "documents":
        return bool(prog.get("available_documents") or prog.get("no_documents"))
    return bool(prog.get("eligibility"))


def diagnose_relaxation(sites: SiteRepository, programs: list[dict], cfg: EngineConfig, exclude: tuple[str, ...] = ()) -> dict:
    """Per unmatched need, apply the ladder in order and keep the first (minimal) adjustment that recovers sites; pairs
    only when no single adjustment helps; at most cfg.max_adjustments evaluations."""
    word = {"schedule_time": "schedule", "schedule": "schedule", "location": "location", "intake": "intake",
            "documents": "documents", "eligibility": "eligibility"}
    limit = cfg.result_limit
    report, per_need, evaluated = {}, [[] for _ in programs], 0
    pending = [i for i, p in enumerate(programs) if not _count(sites, p, limit)]
    for rung in (r for r in RELAXATION_ORDER if r not in exclude):
        if not pending or evaluated >= cfg.max_adjustments:
            break
        for i in list(pending):
            if evaluated >= cfg.max_adjustments:
                break
            if not _applicable(programs[i], rung):
                continue
            n = _count(sites, _apply_rung(programs[i], rung), limit)
            evaluated += 1
            report[f"need-{i + 1}:{rung}"] = n
            if n > 0:
                per_need[i].append(word[rung])
                pending.remove(i)
    for i in list(pending):
        if evaluated >= cfg.max_adjustments:
            break
        rungs = [r for r in ("schedule", "location", "intake") if r not in exclude and _applicable(programs[i], r)]
        for a_, b_ in itertools.combinations(rungs, 2):
            if evaluated >= cfg.max_adjustments:
                break
            n = _count(sites, _apply_rung(_apply_rung(programs[i], a_), b_), limit)
            evaluated += 1
            report[f"need-{i + 1}:{a_}+{b_}"] = n
            if n > 0:
                per_need[i].append(f"{word[a_]}+{word[b_]}")
                break
    union = []
    for found in per_need:
        for combo in found[:1]:
            for f in combo.split("+"):
                if f not in union:
                    union.append(f)
    minimal = ["+".join(union[:cfg.max_fallback_questions])] if union else []
    return {"report": report, "per_need": [f[:1] for f in per_need], "minimal": minimal, "evaluated": evaluated}


def fallback_question(empty_need_ids: list[str], names: dict, diagnosis: dict, fb_asked: dict) -> tuple[str, list[str], list[str]] | None:
    """One question covering every unmatched need: name each need and the constraints whose relaxation would help.
    Returns (text, asked need ids, field words) or None when nothing is left to ask."""
    parts, asked_ids, fields_asked = [], [], []
    for i, nid in enumerate(empty_need_ids):
        alts = (diagnosis["per_need"][i] if i < len(diagnosis.get("per_need", [])) else []) or ["location", "schedule"]   # intake: never a filter
        fields = []
        for combo in alts:
            for f in combo.split("+"):
                if f not in fields and f not in fb_asked.get(nid, []):
                    fields.append(f)
        if not fields:
            continue
        fb_asked.setdefault(nid, []).extend(fields)
        asked_ids.append(nid)
        fields_asked += fields
        parts.append(f"{names.get(nid, nid)} (your {' or '.join(FIELD_WORD[f] for f in fields)})")
    if not parts:
        return None
    text = ("I could not find any places for " + "; ".join(parts) +
            ". Could any of those be changed, and if so, to what? Please answer for each need.")
    return text, asked_ids, fields_asked


def resolve_prompt(needs: list[dict], question_text: str, reply: str) -> list[dict]:
    need_desc = "; ".join(f"{n['need_id']} = {n['service_categories']}" for n in needs) or "need-1"
    extra_fmt = ("; available_documents array from [birth_certificate, insurance_card, lease, photo_id, proof_of_address, proof_of_income, social_security, utility_bill]; "
                 "eligibility array from [disability, family, homeless, low_income, medicaid, pregnant, resident, senior, uninsured, veteran, youth]")
    example = "{" + ", ".join(f"\"{f}\": ..." for f in FALLBACK_FIELDS) + "}"
    return [{"role": "system", "content": "You interpret a person's reply to a resource-search agent that asked whether a constraint could be relaxed after an empty search. "
             f"For each need and each of the fields {', '.join(FALLBACK_FIELDS)} decide: \"keep\" (not mentioned or cannot change), \"none\" (the person explicitly says any value is fine / they have no preference / no longer need that constraint), "
             "\"adjustable\" (the person says they can change or adjust it but does not name a new specific value), or a new concrete value in the search format "
             "(location {\"counties\":[...]}/{\"cities\":[...]}/{\"zipcodes\":[...]}; schedule {\"day\":\"mon\"..\"sun\",\"time\"/\"start_time\"/\"end_time\":\"HH:MM\"} or {\"requires_24_hours\":true}; "
             f"intake_methods array from [appointment, call, email, mail, online, text, walk_in]{extra_fmt}). A statement about one need does not apply to the other need. "
             f"Output ONLY compact JSON: {{\"need-1\": {example}, \"need-2\": {{...}}}}"},
            {"role": "user", "content": f"Needs: {need_desc}\nAgent asked: {question_text}\nPerson replied: {reply}"}]


_LEX = {"location": ("location", "county", "city", "zip", "area", "town", "place", "move", "travel", "elsewhere", "nearby"),
        "schedule": ("schedule", "day", "time", "hour", "week", "morning", "afternoon", "evening", "monday", "tuesday", "wednesday",
                     "thursday", "friday", "saturday", "sunday", "24"),
        "intake_methods": ("intake", "method", "call", "phone", "email", "mail", "online", "walk", "person", "appointment", "text", "apply", "contact"),
        "available_documents": ("document", "paperwork", "photo id", "proof", "certificate", "lease", "insurance", "social security", "utility bill"),
        "eligibility": ("eligib", "qualif", "veteran", "senior", "income", "disab", "homeless", "pregnan", "medicaid", "uninsured", "resident", "youth", "family")}
_CONTROL = re.compile(r"^\W*(keep|none|adjustable|flexible|can change|any)\W*$", re.I)
_FLEX = re.compile(r"\b(or something else|or anything else|anything else (works|is fine)|whatever works|any (method|way|location|time|day) (works|is fine)|or whatever|doesn.t matter|don.t mind)\b")
_ANYWHERE = re.compile(r"\b(nearby|anywhere|any (location|area|place|county|city|where)|surrounding|other (areas|counties|places|cities)|wherever)\b")


def interpret_reply(raw: str, needs: list[dict], question_text: str, reply: str, allowed: set | None,
                    vocab: Vocabulary) -> tuple[dict, list]:
    """Turn the model's reading of a fallback reply into (overrides, adjustable). Every value is re-grounded in the
    person's own words: a literal location in the reply beats the model's reading, a weekday the person did not say is
    corrected or dropped, and time literals must be traceable."""
    obj = parse_json_object(raw) or {}
    overrides, adjustable = {}, []
    ranges = time_ranges(reply)
    low = reply.lower()
    mentioned = {f for f, words in _LEX.items() if any(w in (question_text + " " + reply).lower() for w in words)}
    for n in needs:
        entry = obj.get(n["need_id"]) if isinstance(obj.get(n["need_id"]), dict) else {}
        for f in FALLBACK_FIELDS:
            action = entry.get(f, "keep")
            if isinstance(action, list):
                flags = [str(x).strip().lower() for x in action if isinstance(x, str) and _CONTROL.match(str(x))]
                action = [x for x in action if not (isinstance(x, str) and _CONTROL.match(str(x)))]
                if not action:
                    action = ("adjustable" if any(fl.startswith(("adjust", "flex", "can")) for fl in flags)
                              else ("none" if any(fl.startswith(("none", "any")) for fl in flags) else "keep"))
            if isinstance(action, str) and action.strip().lower().strip("}\"' ") == "keep":
                continue
            if f not in mentioned:
                continue
            key = (n["need_id"], f)
            if allowed is not None and key not in allowed:
                continue
            if _FLEX.search(low) and f in ("intake_methods", "location", "schedule"):
                overrides[key] = NONE
                continue
            if f == "location":
                lit = recover_location(reply, vocab)
                if lit and lit != n.get("location"):
                    overrides[key] = lit
                    continue
            if isinstance(action, str) and action.strip().lower().strip("}\"' ") in ("adjustable", "can change", "flexible"):
                adjustable.append(key)
                continue
            norm = norm_field(f, action)
            if norm in (UNKNOWN, EMPTY):
                continue
            if f == "location" and isinstance(norm, dict):
                if norm.get("counties"):
                    norm["counties"] = [c.upper().replace(" COUNTY", "").strip() for c in norm["counties"]]
                grounded = {k: [v for v in vals if re.search(r"\b" + re.escape(str(v).lower()) + r"\b", low)] for k, vals in norm.items()}
                grounded = {k: v for k, v in grounded.items() if v}
                if grounded != norm:
                    if not grounded:
                        adjustable.append(key)   # can move but named nothing usable: ask which place
                        continue
                    norm = grounded
            if f == "schedule" and isinstance(norm, dict) and norm.get("day"):
                days = [d for d, pats in VALUE_LITERALS["day"].items() if any(re.search(p, low) for p in pats)]
                if norm["day"] not in days:
                    if len(days) == 1:
                        norm["day"] = days[0]
                    else:
                        norm = {k: v for k, v in norm.items() if k != "day"}
                        if not norm:
                            continue
            if f == "schedule" and isinstance(norm, dict):
                if "time" in norm:
                    for a, b in ranges:
                        if norm["time"] == a:
                            norm = {k: v for k, v in norm.items() if k != "time"} | {"start_time": a, "end_time": b}
                            break
                times = [norm.get(k) for k in ("time", "start_time", "end_time") if norm.get(k)]
                if any(not time_supported(t, reply) for t in times):
                    if len(ranges) == 1:
                        norm = {k: v for k, v in norm.items() if k not in ("time", "start_time", "end_time")} | {"start_time": ranges[0][0], "end_time": ranges[0][1]}
                    else:
                        norm = {k: v for k, v in norm.items() if k not in ("time", "start_time", "end_time")}
                        if not norm:
                            continue
            overrides[key] = norm
    if "location" in mentioned and _ANYWHERE.search(low):
        new_lit = recover_location(reply, vocab)
        for n in needs:
            key = (n["need_id"], "location")
            if key not in overrides or overrides[key] == NONE or new_lit is None or overrides[key] == new_lit:
                if new_lit is None or new_lit == n.get("location"):
                    overrides[key] = NONE
                    adjustable[:] = [a for a in adjustable if a != key]
    return overrides, adjustable


def followup_question(adjustable: list, n_needs: int) -> str:
    labels = ", ".join(sorted({FIELD_LABEL.get(f, f) for _, f in adjustable}))
    return (f"Thanks. Which specific {labels} would work for you instead (or is any value fine)?"
            + (" Please answer for each need." if n_needs > 1 else ""))


def apply_overrides(packet: Packet, overrides: dict) -> None:
    """Apply (need_id, field) -> value overrides to every interpretation in place."""
    merged = {}
    for c in packet.candidates:
        if c.is_unresolved:
            merged[c.key] = c
            continue
        art = copy.deepcopy(c.artifact)
        changed = False
        for n in art["needs"]:
            for (need_id, f), action in overrides.items():
                if need_id in (n["need_id"], "*") and action is not None and n.get(f) != action:
                    n[f] = action
                    changed = True
        if changed:
            c.key, c.artifact = canon_intake(art)
            c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))


def encode_overrides(overrides: dict) -> list:
    return [[k[0], k[1], v] for k, v in overrides.items()]


def decode_overrides(items: list) -> dict:
    return {(a, b): v for a, b, v in items}


# ----------------------------------------------------------------------------------------------------------------
# why nothing matched (shown with an empty plan): the filters one at a time, and what one change would find
# ----------------------------------------------------------------------------------------------------------------
TRACE_LIMIT = 20     # the repository returns at most this many: a count of 20 reads "20 or more"
DAYS = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday", "sat": "Saturday",
        "sun": "Sunday"}


def _words(values) -> str:
    return ", ".join(str(v).replace("_", " ") for v in values)


def _schedule_words(sch: dict) -> str:
    if sch.get("requires_24_hours"):
        return "open 24 hours"
    day = f"open {DAYS[sch['day']]}" if sch.get("day") in DAYS else "open"
    at = sch.get("time") or (f"{sch.get('start_time', '')}-{sch.get('end_time', '')}".strip("-"))
    return f"{day} at {at}" if at else day


FILTERS = (   # (relaxation rung, field shown, what the filter keeps, what relaxing it means)
    ("schedule", "schedule", lambda a: _schedule_words(a["schedule"]), "any day or time"),
    ("intake", "intake_methods", lambda a: "apply by " + _words(a["intake_methods"]), "any way of applying"),
    ("documents", "available_documents", lambda a: "documents you have: " + (_words(a["available_documents"]) or "none")
     if a.get("available_documents") or not a.get("no_documents") else "asks for no documents", "ignore documents"),
    ("eligibility", "eligibility", lambda a: "for " + _words(a["eligibility"]), "places open to everyone"),
)


def explain(sites: SiteRepository, args: dict, area: str, reach: dict | None = None) -> dict:
    """The search of one need, filter by filter: {"steps": [{"label", "count"}], "relax": [{"field", "label", "count"}],
    "limit"}. `area`: where it searched, in words; `reach`: with a starting point, {"label": the distance agreed,
    "count": matches within it, "farther": the nearest match beyond it in words, or ""}."""
    base = copy.deepcopy(args)
    for rung, *_ in FILTERS:
        base = _apply_rung(base, rung)
    cat = _words(args.get("service_categories") or []) or "any service"
    steps = [{"label": f"{cat} in {area}", "count": _count(sites, base, TRACE_LIMIT)}]
    cur = base
    for rung, fieldname, kept, _ in FILTERS:
        if _applicable(args, rung):
            cur = {**cur, fieldname: copy.deepcopy(args.get(fieldname))}
            if rung == "documents" and args.get("no_documents"):
                cur["no_documents"] = True
            steps.append({"label": kept(args), "count": _count(sites, cur, TRACE_LIMIT)})
    matched = steps[-1]["count"]
    if reach:
        steps.append({"label": f"within {reach['label']}", "count": reach["count"]})
    # a change is offered only when it finds more places in the area than the search did (a capped count can't tell)
    relax = [r for r in ({"field": fieldname, "label": label, "count": _count(sites, _apply_rung(args, rung), TRACE_LIMIT)}
                         for rung, fieldname, _, label in FILTERS if _applicable(args, rung)) if r["count"] > matched]
    if reach and reach.get("farther"):
        relax.append({"field": "travel", "label": f"go farther: {reach['farther']}", "count": matched})
    return {"steps": steps, "relax": relax, "limit": TRACE_LIMIT}
