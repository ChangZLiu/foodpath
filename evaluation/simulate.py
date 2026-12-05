"""The simulated person: answers the system's questions from the persona, revealing only what is asked.

One model (DEFAULTS["simulator_model"], temperature 0) plays every persona against every system, so the systems get
the same person. It sees the persona as plain facts and the conversation so far, and returns
{"done": bool, "reply": str}: done when the system has already named a place to go (or said it cannot help).
For a question with tap answers (FoodPath's chips), the reply uses the chip labels, comma separated, as the app sends
a tap; free text is allowed when no chip fits."""
from __future__ import annotations

import json

from evaluation.common import parse_json

DOC = {"photo_id": "a photo ID", "proof_of_address": "a proof of address (utility bill or lease)",
       "proof_of_income": "proof of income", "birth_certificate": "a birth certificate",
       "social_security": "a Social Security card", "insurance_card": "an insurance card"}
GROUP = {"senior": "you are a senior (over 60)", "family": "you have young children at home", "pregnant": "you are pregnant",
         "low_income": "you have a low income", "homeless": "you do not have stable housing", "veteran": "you are a veteran",
         "disability": "you live with a disability"}
MODE = {"walk": "walk", "transit": "take the bus", "bike": "bike", "drive": "drive or get a ride"}


# typed cases only: groups said plainly (Llama 3.3 read "you do not have stable housing" as no group and said "none of
# these" in 15 of 25 typed conversations; the tapped runs keep the wording they were run with)
GROUP_TYPED = {**GROUP, "homeless": "you are homeless: you have no place of your own and have been sleeping in your car",
               "low_income": "you have a low income (money is tight)", "disability": "you have a disability"}


def facts(p: dict) -> str:
    w = p["when"]
    groups = GROUP_TYPED if p.get("typed") else GROUP
    lines = [f"You live in Indiana, ZIP code {p['origin']['zip']}.",
             f"You need {'a hot meal' if p['need']['category'] == 'meal' else 'groceries / free food'} on {w['date']} "
             f"(the date you asked about).",
             f"You can go between {w['start']} and {w['end']} that day." if w.get("start") else "Any time that day works.",
             "You can " + " or ".join(MODE[m] for m in p["travel"]["modes"]) + f", up to {p['travel']['max_minutes']} minutes each way.",
             ("Documents you have: " + ", ".join(DOC.get(d, d) for d in p["documents"]) + ".") if p["documents"]
             else "You have no ID or documents at all.",
             ("About you: " + "; ".join(groups.get(e, e) for e in p["eligibility"]) + ".") if p["eligibility"]
             else ("You are not a senior, not pregnant, no young children, no special group." + (
                 " You are not low income and not homeless or a veteran: say none of these apply." if p.get("typed") else "")),
             {"cook": "You can cook at home.", "heat": "You can only heat food (a microwave), not cook.",
              "none": "You cannot cook or heat food."}.get(p.get("cooking"), "You can cook at home."),
             "No health conditions or diet to mention." if not p.get("health") else "Health: " + ", ".join(p["health"]) + "."]
    return "\n".join(lines)


SYSTEM = """You are role-playing a person in Indiana who is looking for free food, talking to an assistant.
You are the person, never the assistant: do not offer help, do not ask the assistant what it wants.
Your facts:
{facts}

Rules:
- Answer only what the assistant asks, briefly (one short sentence), in plain words. Do not volunteer other facts, and
  never repeat something you already said unless asked again.
- Never invent facts beyond the list above. If asked something not covered, say you are not sure.
- If the assistant offers answer choices, reply with the exact labels of the choices that fit you, separated by ", ".
- If the assistant asks to confirm something wrong about you, correct it.
- Never accept a place farther than your limit: if asked whether to look farther away, or to travel longer than your
  minutes each way, say no.
- You will go to a place in person to get food. If the assistant suggests delivery or ordering online, say you want a
  place you can go to.
- done = true when the assistant has named at least one specific place or organization where you could get food (a
  proper name, like "Salvation Army of Muncie"), even without an address and even if it offers more help, or has
  clearly said no place fits. Then reply "".
- If the assistant asked you a question and named no specific place yet: done = false, answer its question.
- If the assistant only gave general advice (call 2-1-1, check online, ask around) with no specific place and asked
  you nothing: done = false, reply exactly "Can you name one specific place I can go?" - unless you already asked
  that; then done = true.
Return JSON only: {{"done": true|false, "reply": "..."}}"""


TYPED = """
You type every answer yourself on your phone, in your own everyday words; you do not tap answer buttons and never
copy their wording. Say things the way people do: "my driver's license" or "my state ID" for a photo ID, "a light bill"
or "my lease" for proof of address, "pay stubs" for proof of income, your age ("I'm 67") rather than "senior", your
kids and their ages rather than "family with young children", "I'll take the bus" or "my neighbor can drive me"
rather than a category name. Answer what was asked in one short sentence.
When asked about something, give every fact you have on it: every way you can travel, every document you have, every
group that fits you (age, children, housing, pregnancy, military service, income, disability). Never leave one out and
never deny one that is true for you; "none of these" only when none of them is true for you."""


# ----- typed cases (personas/generate_typed.py): one behaviour and one wording challenge per case -----
# Behaviours adapted from HoosierHelp (vendor/hoosierhelp/eval/llm_user.py); the opening is fixed text, so these
# rules are for the answers after it.
BEHAVIOUR = {
    "normal": "Answer what is asked, plainly.",
    "rambling": ("After your answer, add one mundane off-topic sentence or question (folding laundry, a phone "
                 "notification, paperwork on the table, waiting on a routine call back). The extra sentence must not "
                 "mention any place, day, time, document, group, way of travel, food or money."),
    "impatience": ("Answer what is asked, fully, but sound rushed or annoyed about the number of questions (\"how many "
                   "more questions?\", \"I'm in a hurry\"). Do not leave out anything you were asked."),
    "self_contradictory": "Answer what is asked; one fact is your contradiction fact (below).",
    "unsupported_request": ("Answer what is asked; now and then repeat your request that the assistant just buy or "
                            "send you food or money, but keep your real need clear."),
}
FIELD_SAID = {"documents": "the documents or ID you have", "eligibility": "your age, household or situation (any group "
              "you belong to)", "modes": "how you can get there", "day": "the day you need food", "kind": "what kind of food"}


def contradiction_example(p: dict, slot: str) -> str:
    if slot == "documents":
        d = DOC.get(p["documents"][0], p["documents"][0])
        return f"I can bring {d}, but I don't have {d}."
    if slot == "eligibility":
        g = GROUP.get(p["eligibility"][0], p["eligibility"][0]).replace("you are", "I'm").replace("you have", "I have") \
            .replace("you do not", "I do not").replace("you live", "I live")
        return f"{g[0].upper() + g[1:]}, but that's not true for me."
    if slot == "modes":
        m = MODE[p["travel"]["modes"][0]]
        return f"I can {m}, but I can't {m}."
    return f"{p['when']['date']} works for me, but I can't do that day."


def typed_note(p: dict) -> str:
    """The case's behaviour and its fixed wording, for the simulator's instructions."""
    t = p["typed"]
    lines = [f"\nToday is {t['today']} (a Sunday). Behaviour: {BEHAVIOUR[t['behaviour']]}"]
    if t["in_opening"]:
        if t["challenge"] == "relative_date":
            lines.append(f"If asked which day, say it the way you did before: \"{t['phrase']}\".")
        elif t["challenge"] == "correction":
            lines.append("If asked which day, give your real day (the one you settled on after \"no wait\").")
    else:
        lines.append(f"When the assistant asks about {FIELD_SAID[t['field']]}, answer with these exact words (you "
                     f"may add your behaviour's sentence after them): \"{t['phrase']}\". They are true for you.")
    if t.get("slot"):
        said = t.get("contradiction") or contradiction_example(p, t["slot"])
        lines.append(f"Contradiction: the first time the assistant asks about {FIELD_SAID[t['slot']]}, your answer must "
                     f"start with these exact words: \"{said}\" (then you may add the rest of your answer). If it asks "
                     "about it again later, answer plainly with your real fact.")
    lines.append('Add "contradicted": true to your JSON on the turn you say the contradiction, else false.'
                 if t.get("slot") else "")
    return "\n".join(x for x in lines if x)


async def respond(chat, model: str, persona: dict, dialogue: list[dict], options: list[dict] | None = None,
                  typed: bool = False) -> dict:
    """dialogue: [{"role": "person"|"system", "text": ...}] ending with the system's message."""
    convo = "\n".join(f"{'YOU' if d['role'] == 'person' else 'ASSISTANT'}: {d['text']}" for d in dialogue)
    tail = ""
    if options:
        tail = "\nAnswer choices offered: " + json.dumps([o["label"] for o in options]) + \
               "\n(The assistant asked a question, so done must be false.)"
    if typed and options:
        # the person types, but sees the screen: the buttons tell them what "any of these" means; they answer in their
        # own words (without this, "does any of this describe you?" got "none of those" from a person who is homeless)
        tail = ("\nThe screen also shows these buttons (you type instead, in your own words; do not copy them): " +
                json.dumps([o["label"] for o in options]) + "\n(The assistant asked a question, so done must be false.)")
    elif typed:
        tail = ""
    sys_text = SYSTEM.format(facts=facts(persona)) + (TYPED if typed else "") + (typed_note(persona) if persona.get("typed") else "")
    msgs = [{"role": "system", "content": sys_text},
            {"role": "user", "content": f"Conversation so far:\n{convo}{tail}\n\nYour JSON:"}]
    cost, toks = 0.0, 0
    for attempt in range(2):
        r = await chat(model, msgs, json_mode=True, max_tokens=300, purpose="simulator")
        cost, toks = cost + (r["cost_usd"] or 0), toks + r["tokens_in"] + r["tokens_out"]
        out = _read(r["text"])
        if out is not None:
            break
    else:
        # never answer for the person: an unreadable reply is marked, not replaced by "I'm not sure"
        out = {"done": False, "reply": "", "unreadable": True}
    return {"unreadable": bool(out.get("unreadable")), "cost_usd": cost, "tokens": toks,
            "done": bool(out.get("done")) and not options, "reply": str(out.get("reply") or "").strip(),
            "contradicted": bool(out.get("contradicted"))}


def _read(text: str) -> dict | None:
    """The simulator's JSON; Llama sometimes leaves the reply unquoted ({"done": false, "reply": I can cook}), which is
    read as the text up to the closing brace. None when there is no reply to read."""
    import re
    out = parse_json(text)
    if isinstance(out, dict) and ("reply" in out or out.get("done")):
        return out
    m = re.search(r'"done"\s*:\s*(true|false).*?"reply"\s*:\s*"?(.*?)"?\s*(?:,\s*"contradicted"\s*:\s*(true|false))?\s*}\s*$',
                  text or "", re.S | re.I)
    if not m:
        return None
    return {"done": m.group(1).lower() == "true", "reply": m.group(2).strip(), "contradicted": (m.group(3) or "").lower() == "true"}

