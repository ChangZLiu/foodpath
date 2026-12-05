"""Person-facing wording of questions, with output validation (design section 12, issue 2: the demo's questions
suggested options and confused intake method with delivery). A model draft is kept only if it is a single question,
lists no options, and mentions every target field; otherwise a deterministic template is used."""
from __future__ import annotations

import re

from .controller import Question
from .vocab import DOCUMENTS, ELIGIBILITY, FIELD_LABEL, INTAKE_METHODS

WORDING_SYSTEM = """You write the next message of a friendly assistant that helps people find food and basic-needs services.
Write ONE short, plain-language question (at most two sentences, no lists, no tool calls).
Never suggest or list example answers or options. Ask whether the person has a requirement, or no preference.
"Intake method" means how the person contacts or applies to the service (calling, walking in, applying online, an appointment), never how food is delivered."""

FIELD_KEYWORDS = {"location": ("where", "location", "city", "county", "zip", "area", "town"),
                  "schedule": ("schedule", "day", "time", "when", "hours"),
                  "intake method": ("contact", "apply", "reach", "get in touch", "sign up", "intake"),
                  "available documents": ("document", "paperwork", "id"),
                  "eligibility": ("eligib", "qualif", "situation", "apply to you", "group")}
FIELD_PHRASE = {"location": "where you'd like to go (a city, county or ZIP code)",
                "schedule": "which day or time works for you",
                "intake method": "how you'd prefer to contact or apply to a place",
                "available documents": "which documents you have with you",
                "eligibility": "anything about your situation a program might ask about"}
_OPTION_LIST = re.compile(r"\b(such as|for example|e\.g\.|like a|options? (are|include))\b|:\s*$|\n\s*[-*•\d]"
                          r"|\b(like|including)\b[^?.]*,[^?.]*\bor\b", re.I)   # "like calling, going in person, or applying online"
# the engine's own notation leaking into a person-facing question: quoted or bracketed values, snake_case ids, need ids
_RAW = re.compile(r'["{}\[\]]|\b[a-z]+_[a-z_]+\b|\bunknown\b|\bneed-\d', re.I)
_VOCAB = [v.replace("_", " ") for v in INTAKE_METHODS + DOCUMENTS + ELIGIBILITY if len(v) > 4] + \
         ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "walk-in", "walk in"]


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# The fallback questions: one short question per topic with examples of answers the search understands. Unlike a model
# draft (rejected if it lists options, which could name values the data does not have), these are written here.
TEMPLATE = {
    "location": "Where should I look? Your town, your county or your ZIP code is fine.",
    "intake method": "How do you want to get help? For example: just walk in, call first, make an appointment, or apply online.",
    "schedule": "When can you go? For example: \"Saturday morning\", \"weekdays after 5 pm\", or \"any day\".",
    "available documents": "Which documents can you bring? For example: a photo ID, proof of address (like a utility bill or lease), "
                           "or proof of income.",
    "eligibility": "Does any of this describe your situation? For example: you're a senior, a veteran, pregnant, living with a "
                   "disability, or without stable housing. You don't have to share this.",
}
_ORDER = ("location", "intake method", "schedule", "available documents", "eligibility")
_SENSITIVE = {"available documents", "eligibility"}


# Asked again because the last answer could not be read: say so, and ask in a form that is easier to match.
RETRY = {
    "location": "Could you send your 5-digit ZIP code or your county instead? For example: \"46617\" or \"St. Joseph County\".",
}


def retry_intro(labels: list[str], reply: str) -> str:
    said = " ".join(reply.split())
    said = f'"{said[:60]}…"' if len(said) > 60 else f'"{said}"'
    if labels == ["location"]:
        return f"Sorry, I couldn't match {said} to a town, county or ZIP code in the Indiana 211 list."
    return f"Sorry, I couldn't tell your {_join(labels)} from {said}."


def template_question(labels: list[str], needs: list[str], retry: list[str] = (), reply: str = "") -> str:
    """`retry`: the labels asked before whose answer could not be read (`reply`, the person's last message)."""
    labels = sorted(labels, key=lambda l: _ORDER.index(l) if l in _ORDER else len(_ORDER))
    parts = [(RETRY.get(l) if l in retry else None) or TEMPLATE.get(l, f"Could you tell me {FIELD_PHRASE.get(l, l)}?") for l in labels]
    text = _template(labels, parts, needs)
    if retry:
        text = retry_intro([l for l in labels if l in retry], reply) + "\n" + text
    return text


def _template(labels: list[str], parts: list[str], needs: list[str]) -> str:
    sensitive = set(labels) <= _SENSITIVE
    skip = 'If none of this is true for you, just say "none".' if sensitive else \
        ('If it doesn\'t matter to you, just say "no preference".' if len(parts) == 1 else
         'If either doesn\'t matter to you, just say "no preference".' if len(parts) == 2 else
         'If any of these don\'t matter to you, just say "no preference".')
    each = f"\nPlease answer for each: {_join(needs)}." if len(needs) > 1 else ""
    if len(parts) == 1:
        return f"{parts[0]}\n\n{skip}{each}"
    intro = "Two quick questions, some places ask for these:" if sensitive else \
        f"{'Two' if len(parts) == 2 else 'A few'} quick questions so I only suggest places that work for you:"
    return intro + "\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(parts, 1)) + f"\n\n{skip}{each}"


def valid_question(text: str, labels: list[str]) -> bool:
    t = (text or "").strip()
    if not t or len(t) > 400 or t.count("?") < 1 or t.count("?") > 2 or "<tool_call>" in t:
        return False
    low = t.lower()
    if _OPTION_LIST.search(t) or _RAW.search(t) or sum(1 for v in _VOCAB if v in low) >= 2:
        return False
    return all(any(k in low for k in FIELD_KEYWORDS.get(l, (l,))) for l in labels)


def wording_prompt(conversation: str, instruction: str) -> list[dict]:
    return [{"role": "system", "content": WORDING_SYSTEM},
            {"role": "user", "content": "Conversation so far:\n" + conversation + "\n\n" + instruction}]


def question_targets(q: Question, names: dict[str, str]) -> tuple[list[str], list[str]]:
    if q.is_group:
        labels = sorted({FIELD_LABEL.get(f, f) for _, f in q.scope["pairs"]})
        needs = sorted({names.get(nid, nid) for nid, _ in q.scope["pairs"]})
    else:
        labels = [FIELD_LABEL.get(q.scope["field"], q.scope["field"])]
        needs = [names.get(q.scope.get("need_id", ""), q.scope.get("need_id", ""))]
    return labels, needs


def instruction_for(q: Question, labels: list[str], needs: list[str]) -> str:
    if q.is_group:
        return (f"Ask the person, in one short low-burden message, about their {_join(labels)} for {_join(needs)}. "
                "Ask only these facts; do not repeat facts already answered. If there are two needs, ask them to answer for each.")
    return f"Ask the person one short, specific question to settle this: {q.text}"


def contradiction_text(q: Question, names: dict[str, str]) -> str:
    label = FIELD_LABEL.get(q.scope.get("field", ""), q.scope.get("field", ""))
    need = names.get(q.scope.get("need_id", ""), "")
    return (f"I want to make sure I have your {label} right{' for ' + need if need else ''}: "
            f"what {label} can you actually use, or do you have no requirement?")


def reason_for(q: Question, labels: list[str], retry: list[str] = ()) -> str:
    if retry:
        return f"I need your {_join(list(retry))} to search, and your last answer didn't give me one I could use."
    if q.qid.endswith(":contradiction"):
        return f"Your messages said different things about your {_join(labels)}."
    if q.is_group:
        return f"So I only suggest places that fit your {_join(labels)}."
    return f"Your answer changes which places fit your {_join(labels)}."


# ----------------------------------------------------------------------------------------------------------------
# tap-to-select answers: documents and situation as chips, read exactly (no model), and the saved-choices check
# ----------------------------------------------------------------------------------------------------------------
CHIP_FIELDS = {"available_documents": "documents", "eligibility": "situation"}     # field -> chip group
CHIP_LABELS = {
    "documents": {"photo_id": "Photo ID", "proof_of_address": "Proof of address (utility bill or lease)",
                  "proof_of_income": "Proof of income", "birth_certificate": "Birth certificate",
                  "social_security": "Social Security card", "insurance_card": "Insurance card",
                  "none_documents": "No documents"},
    # always offered: the groups food places most often set programs aside for (about 1 in 5 food places in the data
    # is limited to a group, mostly these); others join when enough food places in all the data use them (situation_extra)
    "situation": {"senior": "Senior (60+)", "pregnant": "Pregnant", "family": "Family with young children",
                  "none_situation": "None of these"},
}
NONE_CHIP = {"documents": "none_documents", "situation": "none_situation"}
SITUATION_MORE = {"low_income": "Low income", "disability": "Living with a disability", "youth": "Young person",
                  "resident": "Local resident", "medicaid": "On Medicaid", "veteran": "Veteran",
                  "homeless": "Without stable housing", "uninsured": "No health insurance"}
EXTRA_MIN = 25          # food places in the whole site data limited to a group before that group gets a chip


def situation_extra(sites) -> list[str]:
    """Groups beyond the usual three that at least EXTRA_MIN food places in all the data are limited to: the same chips
    for every search, wherever it is (Indiana 2026-11: low income 45, disability 32, youth 30; veterans 4)."""
    counts: dict[str, int] = {}
    for s in sites or ():
        if "Food Assistance" in s.categories:
            for e in s.eligibility:
                counts[e] = counts.get(e, 0) + 1
    return [e for e in SITUATION_MORE if counts.get(e, 0) >= EXTRA_MIN]


CHIP_QUESTION = {("documents",): "Which documents can you bring?",
                 ("situation",): "Does any of this describe you? You don't have to share this.",
                 ("documents", "situation"): "Which documents can you bring, and does any of this describe you? Tap all that apply."}


def chip_question(fields, needs: list[str]) -> str:
    """The question above the chips: short, since the chips show every answer (the long wording with examples is for
    typed answers)."""
    groups = tuple(g for g in ("documents", "situation") if g in {CHIP_FIELDS[f] for f in fields if f in CHIP_FIELDS})
    each = f"\nPlease answer for each: {_join(needs)}." if len(needs) > 1 else ""
    return CHIP_QUESTION[groups] + each


def chip_options(fields, extra: list[str] = ()) -> list[dict]:
    """The chips for a question about documents and/or situation, grouped; [] for any other question. `extra`: more
    situation groups to offer (situation_extra), before "None of these"."""
    groups = [CHIP_FIELDS[f] for f in dict.fromkeys(fields) if f in CHIP_FIELDS]
    if not groups or len(groups) != len(set(fields)):
        return []
    out = []
    for g in groups:
        labels = dict(CHIP_LABELS[g])
        if g == "situation":
            none = labels.pop(NONE_CHIP[g])
            labels.update({e: SITUATION_MORE[e] for e in extra if e in SITUATION_MORE})
            labels[NONE_CHIP[g]] = none
        out += [{"id": i, "label": label, "group": g} for i, label in labels.items()]
    return out


def read_picks(text: str, options: list[dict]) -> dict:
    """The chips an answer names ("Photo ID, Lease; Senior"), as field values: a list, or "none" for the group's "None"
    chip. Only groups with a chip named are returned; typed words that are no chip are left to the model."""
    by_label = {o["label"].lower(): o for o in options}
    said = [by_label[p.strip().lower()] for p in re.split(r"[;,]", text or "") if p.strip().lower() in by_label]
    out: dict = {}
    for field, group in CHIP_FIELDS.items():
        ids = [o["id"] for o in said if o.get("group") == group]
        if ids:
            out[field] = "none" if NONE_CHIP[group] in ids else ids
    return out


def saved_summary(documents, eligibility, modes, cooking) -> str:
    """"Last time you told me: ..." for the confirmation that replaces the questions a saved profile answers."""
    from foodpath.core import cooking as CK
    from foodpath.core.travel import MODE_OPTIONS
    mode_label = {o["id"]: o["label"] for o in MODE_OPTIONS}
    lines = []
    if documents:
        lines.append("Documents you can bring: " + ", ".join(CHIP_LABELS["documents"].get(d, d) for d in documents
                                                             if d != "none") or "Documents you can bring: " + CHIP_LABELS["documents"]["none_documents"])
    if eligibility:
        lines.append("Your situation: " + (", ".join({**CHIP_LABELS["situation"], **SITUATION_MORE}.get(e, e) for e in eligibility)
                                           if list(eligibility) != ["none"] else CHIP_LABELS["situation"]["none_situation"]))
    if modes:
        lines.append("Getting there: " + ", ".join(mode_label.get(m, m) for m in modes))
    if cooking in CK.SUMMARY:
        lines.append("Cooking: you " + CK.SUMMARY[cooking])
    return "Last time you told me:\n" + "\n".join(f"• {x}" for x in lines) + "\n\nIs this still right?"


SAVED_OPTIONS = [{"id": "saved_yes", "label": "Yes, still right"}, {"id": "saved_change", "label": "Change"}]
_SAVED_YES = re.compile(r"^\s*(yes|yeah|yep|sure|ok|okay|correct|right|still right|s[ií])\b", re.I)
_SAVED_CHANGE = re.compile(r"\b(change|update|edit|no|not right|wrong|cambiar)\b", re.I)


def read_saved(text: str) -> bool | None:
    """True: use the saved answers; False: ask again; None: neither (read as a message of its own)."""
    if _SAVED_YES.search(text or "") and not re.search(r"\bnot\b", text or "", re.I):
        return True
    return False if _SAVED_CHANGE.search(text or "") else None
