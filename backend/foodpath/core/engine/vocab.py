"""Search vocabulary and value normalization.

Ported from the HoosierHelp benchmark (`eval/scoring.py`, `tools/curated_categories.py`) so the core has no
dependency on the vendored benchmark. Behaviour must stay identical: the research results were measured with it.
"""
from __future__ import annotations

import re
from typing import Any

FIELDS = ("location", "schedule", "intake_methods", "available_documents", "eligibility")
FIELD_LABEL = {"location": "location", "schedule": "schedule", "intake_methods": "intake method",
               "available_documents": "available documents", "eligibility": "eligibility"}
INTAKE_GROUPS = (("location",), ("schedule", "intake_methods"), ("available_documents", "eligibility"))
UNKNOWN, NONE = "unknown", "none"
EMPTY = "__empty__"  # empty container from the model: none if the field was asked, unknown otherwise
NONE_TOKENS = {"none", "no constraint", "no constraints", "any", "no preference", "no", "n/a", "null", "not required",
               "no requirement", "flexible"}
UNKNOWN_TOKENS = {"unknown", "", "?", "not asked", "unasked", "not stated", "unspecified"}

DAY_VALUES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
INTAKE_METHODS = ("appointment", "call", "email", "mail", "online", "text", "walk_in")
# a utility bill or a lease is how people show proof of address: one choice for the person, and a place asking for any
# of the three accepts the others (asked as "Proof of address (utility bill, lease)")
ADDRESS_PROOFS = ("proof_of_address", "utility_bill", "lease")


def with_address_proofs(docs) -> list[str]:
    """The documents a person has, with proof of address standing for a utility bill or lease and the other way round."""
    out = list(dict.fromkeys(docs))
    if any(d in ADDRESS_PROOFS for d in out):
        out += [d for d in ADDRESS_PROOFS if d not in out]
    return out


def canon_documents(docs) -> list[str]:
    """Saved and shown: a utility bill or lease is kept as proof of address."""
    return list(dict.fromkeys("proof_of_address" if d in ADDRESS_PROOFS else d for d in docs))


DOCUMENTS = ("birth_certificate", "insurance_card", "lease", "photo_id", "proof_of_address", "proof_of_income",
             "social_security", "utility_bill")
ELIGIBILITY = ("disability", "family", "homeless", "low_income", "medicaid", "pregnant", "resident", "senior",
               "uninsured", "veteran", "youth")
# eligibility values that reveal health details: encrypted at rest, never logged, off shared cards by default
HEALTH_ELIGIBILITY = frozenset({"disability", "medicaid", "pregnant", "uninsured"})

SERVICE_CATEGORY_DESCRIPTIONS = {
    "Food Assistance": "food pantries, groceries, prepared meals, and nutrition support.",
    "Material Goods": "clothing, diapers, furniture, household goods, and basic supplies.",
    "Housing and Shelter": "shelters, housing search, rent help, and eviction-related housing support.",
    "Utility Assistance": "electric, gas, water, heating, cooling, and shutoff prevention help.",
    "Financial Assistance and Benefits": "cash assistance, benefits, Social Security, debt, budgeting, and help paying urgent bills.",
    "Transportation": "rides, transit help, medical transportation, and transportation assistance.",
    "Legal and Court Help": "civil legal aid, court services, filings, tenant legal help, immigration legal help, and legal clinics.",
    "Public Safety": "police, sheriff, emergency reporting, safety planning, and public safety services.",
    "Health Care": "clinics, hospitals, emergency medical care, screenings, public health, specialty medicine, and general medical care.",
    "Medical Support Services": "medical navigation, medical equipment, prescriptions, health supplies, and prevention support.",
    "Mental Health Care": "counseling, therapy, psychiatric care, crisis assessment, peer support, support groups, and mental health facilities.",
    "Substance Use Services": "detox, recovery, substance use treatment, harm reduction, and recovery support.",
    "Pregnancy and Reproductive Health": "pregnancy, prenatal care, family planning, and reproductive health.",
    "Disability and Rehabilitation": "rehabilitation, disability support, independent living, and accessibility services.",
    "Family and Caregiver Services": "case management, caregiver help, child and family services, and family support.",
    "Education and Youth Programs": "schools, GED, ESL, tutoring, school supplies, youth development, after-school, and student support.",
    "Employment and Job Training": "job search, job training, resumes, work clothing, and employment support.",
    "Disaster and Environmental Services": "disaster recovery, emergency relief, environmental hazards, and cleanup.",
    "Pet and Animal Services": "pet food, animal shelters, animal control, and veterinary-related animal services.",
    "Tax Help": "tax filing, tax issues, tax relief, and tax offices.",
    "Community and Recreation": "community centers, recreation, arts, culture, parks, and activities.",
}

FIELD_VALUE_LEXICON = {
    "photo_id": ["photo id", "photo identification", "driver", "id card", "identification"], "birth_certificate": ["birth certificate"],
    "insurance_card": ["insurance"], "lease": ["lease"], "proof_of_address": ["proof of address", "address proof", "utility bill as proof"],
    "proof_of_income": ["proof of income", "income", "pay stub", "paystub"], "social_security": ["social security"], "utility_bill": ["utility bill"],
    "disability": ["disabilit", "disabled"], "family": ["family", "children", "kids", "child"], "homeless": ["homeless", "stable housing", "unhoused", "no place to live", "nowhere to live", "living in my car", "sin hogar"],
    "low_income": ["low income", "low-income", "income"], "medicaid": ["medicaid"], "pregnant": ["pregnan", "expecting"],
    "resident": ["resident"], "senior": ["senior", "elderly", "older adult"],
    "uninsured": ["uninsured", "no insurance", "without insurance"], "veteran": ["veteran"], "youth": ["youth", "teen", "young"],
}

_DAY_ALIASES = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri",
                "saturday": "sat", "sunday": "sun"}


def _clean(value: Any) -> str:
    return str(value or "").strip()


def string_list(value: Any) -> list[str]:
    if value is None:
        values = []
    elif isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple)):
        values = [item for item in value if isinstance(item, str)]
    else:
        values = []
    result = []
    for item in values:
        clean = _clean(item)
        if clean and clean not in result:
            result.append(clean)
    return result


def location_list(value: Any) -> list[str]:
    normalized = []
    for item in (x.upper() for x in string_list(value)):
        clean = re.sub(r"[^A-Z0-9]+", " ", item).strip()
        clean = re.sub(r"\s+", " ", clean)
        if clean and clean not in normalized:
            normalized.append(clean)
    return normalized


def document_list(value: Any) -> list[str]:
    normalized = []
    for item in string_list(value):
        clean = item.lower()
        if clean in {"empty", "none", "varies"}:
            continue
        if clean and clean not in normalized:
            normalized.append(clean)
    return normalized


def eligibility_list(value: Any) -> list[str]:
    normalized = []
    for item in string_list(value):
        clean = item.lower()
        if clean in {"empty", "none", "varies", "unknown"}:
            continue
        if clean and clean not in normalized:
            normalized.append(clean)
    return normalized


def _time_range(value: Any) -> tuple[str, str]:
    text = _clean(value).lower()
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(?:-|to)\s*(\d{1,2})(?::(\d{2}))?", text)
    if not match:
        return "", ""
    start_hour, start_minute = int(match.group(1)), int(match.group(2) or 0)
    end_hour, end_minute = int(match.group(3)), int(match.group(4) or 0)
    if start_hour < 7 and end_hour <= 12:
        start_hour += 12
        end_hour += 12
    return f"{start_hour:02d}:{start_minute:02d}", f"{end_hour:02d}:{end_minute:02d}"


def _single_time(value: Any) -> str:
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?", _clean(value).lower())
    if not match:
        return ""
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    if hour < 7:
        hour += 12
    if hour > 23 or minute > 59:
        return ""
    return f"{hour:02d}:{minute:02d}"


def normalize_schedule(schedule: Any) -> dict:
    if not isinstance(schedule, dict):
        return {}
    if schedule.get("requires_24_hours"):
        return {"requires_24_hours": True}
    day = _clean(schedule.get("day")).lower()
    day = _DAY_ALIASES.get(day, day)
    result: dict[str, Any] = {}
    if day:
        result["day"] = day
        start_time, end_time, time = _clean(schedule.get("start_time")), _clean(schedule.get("end_time")), _clean(schedule.get("time"))
        if not (start_time and end_time):
            start_time, end_time = _time_range(schedule.get("time"))
        if start_time == "00:00" and end_time == "23:59" and not time:
            return {}
        if start_time and end_time and start_time == end_time:
            result["time"] = start_time
        elif start_time and end_time:
            result["start_time"], result["end_time"] = start_time, end_time
        elif time:
            parsed = _single_time(time)
            if parsed:
                result["time"] = parsed
    return result


def normalize_program_args(args: dict) -> dict:
    """Canonical search_resources arguments (HoosierHelp `normalize_tool_args`)."""
    return {
        "service_categories": string_list(args.get("service_categories")),
        "schedule": normalize_schedule(args.get("schedule") or {}),
        "counties": location_list(args.get("counties")),
        "cities": location_list(args.get("cities")),
        "zipcodes": string_list(args.get("zipcodes")),
        "intake_methods": string_list(args.get("intake_methods")),
        "available_documents": document_list(args.get("available_documents")),
        "eligibility": eligibility_list(args.get("eligibility")),
    }


def category_help(categories) -> str:
    return "\n".join(f"- {c}: {SERVICE_CATEGORY_DESCRIPTIONS.get(c, '')}" for c in categories)
