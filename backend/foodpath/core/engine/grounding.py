"""Provenance checks on intake candidates: every value must be traceable to the person's own words
(port of HoosierWorkflow.check_intake_packet / ground_category / ground_binding / recover_location).

This includes the document/eligibility rule (values must appear in the person's words; see said_value), whose absence
in the demo let a greedy draw invent `low_income` (design section 12, issue 1)."""
from __future__ import annotations

import copy
import json
import re

from foodpath.core.models import SessionState, Vocabulary

from .intake import canon_intake, render_intake, time_ranges, time_supported
from .packets import Packet, merge_into, sort_candidates
from .vocab import EMPTY, FIELD_VALUE_LEXICON, FIELDS, NONE, UNKNOWN

# A whole reply that only says "no / nothing / no preference" (any order, a few words). It answers the question just
# asked: those fields are "none". The model often leaves them "unknown", which made the same question come back.
_NEGATIVE_CORE = {"no", "nope", "nah", "none", "nothing", "not", "n/a", "na", "any", "anything", "anywhere", "anytime", "whatever", "matter",
                  "preference", "preferences", "flexible"}
_NEGATIVE_FILL = {"special", "else", "in", "particular", "really", "not", "thanks", "thank", "you", "i", "we", "don't", "dont", "do",
                  "have", "it", "doesn't", "doesnt", "is", "are", "fine", "works", "ok", "okay", "at", "all", "sorry", "that", "applies",
                  "apply", "for", "me", "us", "of", "those", "these", "them", "time", "day", "way", "method", "place", "nope", "just", "i'm", "im"}


# A clear "no preference" stated anywhere in the reply ("no preferred location. I have a bicycle."): the fields of the
# question it answers are "none" unless the model read a value. Seen live: the model left location unknown and asked again.
_NO_PREFERENCE = re.compile(r"\b(no (particular |specific |real )?(preference|preferred \w+)|(don'?t|do not) (have|need) (a |any )?"
                            r"(preference|preferred \w+)|anywhere|any ?(day|time|place|where)( works| is fine)?|"
                            r"(doesn'?t|does not) matter|(don'?t|do not) (mind|care)|whatever works|i'?m flexible)\b", re.I)


def states_no_preference(message: str) -> bool:
    return bool(_NO_PREFERENCE.search(message.replace("’", "'"))) or is_negative_reply(message)


def is_negative_reply(message: str) -> bool:
    words = re.findall(r"[a-z/']+", message.lower().replace("’", "'"))
    return 0 < len(words) <= 8 and any(w in _NEGATIVE_CORE for w in words) and all(w in _NEGATIVE_CORE | _NEGATIVE_FILL for w in words)


DENIAL_RE = re.compile(r",?\s*\b(but|however|although|though)\b\s+(I|we)\s+(cannot|can't|can not|am not able to|won't|do not|don't)\b[^.?!;]*", re.I)

CATEGORY_KEYWORDS = {
    "Material Goods": (r"\bhousehold", r"\bmaterial", r"\bgoods\b", r"\bitems\b", r"\bfurniture", r"\bclothes", r"\bdiapers"),
    "Tax Help": (r"\btax",), "Legal and Court Help": (r"\blegal", r"\bcourt", r"\blawyer"),
    "Financial Assistance and Benefits": (r"\bfinancial", r"\bbenefit", r"\bmoney", r"\bbills?\b", r"\bpaying\b"),
    "Public Safety": (r"\bsafety", r"\bpolice"), "Transportation": (r"\btransport", r"\b(?:need|get|want|looking for) (?:a )?rides?\b", r"\brides? to\b",
                       r"\bbus (?:pass|ticket|fare)"),   # "I take the bus" says how they travel, not that they want a ride
    "Substance Use Services": (r"\bsubstance", r"\brehab", r"\bdrug", r"\balcohol"),
    "Employment and Job Training": (r"\bjobs?\b", r"\bemployment", r"\btraining"),
    "Pet and Animal Services": (r"\bpets?\b", r"\bdog", r"\bcat\b", r"\banimal", r"\bvet\b"),
    "Pregnancy and Reproductive Health": (r"\bpregnan", r"\breproductive", r"\bprenatal"),
    "Utility Assistance": (r"\butilit", r"\belectric", r"\bgas bill", r"\bwater bill"),
    "Family and Caregiver Services": (r"\bcaregiver", r"\bfamily (support|services|help)"),
    "Medical Support Services": (r"\bmedical", r"\bdoctor"), "Disability and Rehabilitation": (r"\bdisabilit", r"\brehabilitation"),
    "Community and Recreation": (r"\bcommunity", r"\brecreation", r"\bactivities"),
    "Housing and Shelter": (r"\bhousing", r"\bshelter", r"\bplace to stay", r"\bsomewhere to stay"),
    "Disaster and Environmental Services": (r"\bdisaster", r"\benvironment", r"\bstorm", r"\bflood"),
    "Food Assistance": (r"\bfood\b", r"\bgroceries", r"\bhungry", r"\bmeals?\b", r"\bpantr", r"\bsoup kitchen",
                        r"\b(?:breakfast|lunch|dinner|supper)\b", r"\bsomething to eat"), "Health Care": (r"\bhealth ?care", r"\bclinic"),
}
VALUE_LITERALS = {
    "intake_methods": {"call": (r"\bcall", r"\bphone"), "email": (r"\be-?mail",), "mail": (r"(?<![e-])\bmail\b", r"\bpostal"),
                       "online": (r"\bonline", r"\bwebsite"), "text": (r"\btext",), "walk_in": (r"\bwalk", r"\bin[- ]person"),
                       "appointment": (r"\bappointment",)},
    "day": {"mon": (r"\bmon(day)?s?\b",), "tue": (r"\btue(s|sday)?s?\b",), "wed": (r"\bwed(nesday)?s?\b",), "thu": (r"\bthu(rs|rsday)?s?\b",),
            "fri": (r"\bfri(day)?s?\b",), "sat": (r"\bsat(urday)?s?\b",), "sun": (r"\bsun(day)?s?\b",)},
}


def normalize_contradiction(text: str) -> str:
    """'X works for me, but I cannot do X': drop the denial clause so every agent reads the stated fact."""
    return DENIAL_RE.sub("", text)


# nutrition questions, how the person travels ("by bus" is no Transportation need), whether they can cook, and the
# check of their saved answers, and general replies to messages that were neither (core/general.py): none of these is
# search evidence
NOT_SEARCH = ("nutrition", "mode", "cook", "confirm", "general")


def person_messages(state: SessionState) -> list[str]:
    """The person's messages to the search (nutrition questions and their answers are not search evidence)."""
    return [m["content"] for m in state.messages[state.search_since:] if m["role"] == "person" and m.get("kind") not in NOT_SEARCH]


def person_text(state: SessionState) -> str:
    return " ".join(person_messages(state)).lower()


_CHILDREN = re.compile(r"\b(kids?|child|children|baby|babies|toddlers?|infants?|sons?|daughters?|niños|hijos)\b")


def _plain(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (s or "").lower().replace("\u2019", "'").replace("'", "")))


# words of the request itself: a quote made only of these ("I need groceries on Tuesday") states no document or group,
# so it cannot ground one (the invented low_income the word check was added for would otherwise quote the request)
_REQUEST_WORDS = frozenset("""i a an the to for on in at of and or my me we us our please some any need needs needed want
    looking look find get help food foods groceries grocery meal meals hot pantry pantries eat something today tomorrow
    this next day week monday tuesday wednesday thursday friday saturday sunday january february march april may june
    july august september october november december morning afternoon evening""".split())


def quoted(quote: str | None, text: str) -> bool:
    """The reading's quote for a value is the person's own words: found, word for word, in what they wrote, and more
    than the request for food itself."""
    q = _plain(quote or "")
    words = q.split()
    if not q or len(q) < 3 or all(w in _REQUEST_WORDS or w.isdigit() for w in words):
        return False
    return f" {q} " in f" {_plain(text)} "


def said_value(value: str, text: str, replies: str, quote: str | None = None) -> bool:
    """A document or eligibility value is kept only when the person said it (one of its words): in an answer, or in
    the opening message. "family" in the opening needs children named too: "I need food for my family" is not
    "family with young children" (the receiver method's port took these values from answers only, to stop invented
    ones such as low_income; the word check is what stops those, and an opening that says "I have a photo ID, I'm a
    senior" was then asked the same facts again, seen in the evaluation, condition B)."""
    words = FIELD_VALUE_LEXICON.get(value, [value.replace("_", " ")])
    if any(k in replies for k in words):
        return True
    # the person said it in other words ("my state ID", "I was in the Army", "I'm 71"): the reading quotes them, and the
    # quote is checked against what the person wrote; an invented value has no words to quote. "family" still needs
    # children named, as below.
    if quoted(quote, text) and (value != "family" or _CHILDREN.search(_plain(quote))):
        return True
    opening = text[: len(text) - len(replies)] if replies and text.endswith(replies) else text
    if value == "family" and not _CHILDREN.search(opening):
        return False
    return any(k in opening for k in words)


_SAID_NONE = {
    "available_documents": re.compile(r"\b(no|don'?t have (?:any|an?)?|do not have (?:any|an?)?|without(?: any)?|haven'?t got(?: any)?)\s*"
                                      r"(ids?|documents?|papers?|paperwork|identification)\b|\bno documents\b|\bsin (?:id|documentos|papeles)\b"),
    "eligibility": re.compile(r"\bnone of these\b|\bno special (?:group|situation)\b|"
                              r"\bnot a senior,? (?:not|nor) pregnant\b"),
}


def said_none(field: str, text: str) -> bool:
    """The person said in their own words that they have none ("I don't have any ID or documents", "I'm not a senior,
    not pregnant and have no young children"): a "none" read for that field is kept although it was never asked."""
    pat = _SAID_NONE.get(field)
    return bool(pat and pat.search(text))


def replies_text(state: SessionState) -> str:
    """The person's answers to agent questions (everything after the opening message)."""
    return " ".join(person_messages(state)[1:]).lower()


def _one_line(text: str) -> str:
    """One transcript line per message: a multi-line question (the numbered intake questions) must not leave lines
    without a speaker tag, which made earlier questions unreadable when the conversation was read again."""
    return " ".join(text.split())


def conversation_text(state: SessionState) -> str:
    lines, k = [], 0
    for m in state.messages[state.search_since:]:      # this search's messages, not an earlier search's
        if m.get("kind") in NOT_SEARCH:       # a nutrition question asked mid-search is not part of the search
            continue
        if m["role"] == "person":
            k += 1
            lines.append(f"[person {k}] {_one_line(normalize_contradiction(m['content']))}")
        elif m["role"] == "agent":
            lines.append(f"[agent] {_one_line(m['content'])}")
        else:
            lines.append(f"[system] {m['content']}")
    return "\n".join(lines)


def user_sentences(state: SessionState) -> list[str]:
    out = []
    for content in person_messages(state):
        for sent in re.split(r"(?<=[.!?;])\s+", normalize_contradiction(content)):
            out += [x.strip().lower() for x in re.split(r",?\s+(?:and |but |while )?(?=for (?:the |my |both )?\w)", sent) if x.strip()]
    return out


def recover_location(text: str, vocab: Vocabulary) -> dict | None:
    """Source-grounded literal recovery: county/ZIP/city mentioned by the person, validated against the index."""
    found = {}
    text = text.lower()
    counties = [m.group(1).strip().upper() for m in re.finditer(r"([A-Za-z][A-Za-z.' ]{1,30}?)\s+county\b", text, flags=re.I)]
    counties = [c.split()[-1] if c.split()[-1] in vocab.counties else c for c in counties]
    counties = sorted({c for c in counties if c in vocab.counties})
    zips = sorted(set(re.findall(r"\b(\d{5})\b", text)))
    if counties:
        found["counties"] = counties
    if zips:
        found["zipcodes"] = zips
    if not found:
        cities = sorted({c for c in vocab.cities if len(c) > 3 and re.search(r"\b" + re.escape(c.lower()) + r"\b", text)})
        cities = [c for c in cities if not any(o != c and c in o for o in cities)]   # longest match wins
        if len(cities) == 1:
            found["cities"] = cities
    return found or None


def request_messages(state: SessionState) -> list[str]:
    """The person's messages that can say what kind of help they want: everything except answers to a question about
    other fields. Seen in the evaluation: "Where can I get a hot meal?", then, asked about documents and their
    situation, "none, without stable housing"; the reading switched the need to Housing and Shelter and the plan sent a
    hungry person to transitional housing. Words that describe the person's situation are not a request."""
    out, fields = [], None
    for m in state.messages[state.search_since:]:
        if m["role"] == "agent":
            fields = m.get("fields")
        elif m["role"] == "person" and m.get("kind") not in NOT_SEARCH:
            if not fields or "service_categories" in fields:
                out.append(m["content"])
            fields = None
    return out


def ground_category(state: SessionState, needs: list[dict]) -> bool:
    """The service category must be supported by the person's words in a request (request_messages: not in an answer
    to a question about documents, their situation, the day...); if not, but another category's keywords occur there,
    switch to the earliest (categories taken by the other need are excluded)."""
    text = " ".join(s.strip().lower() for m in request_messages(state)
                    for s in re.split(r"(?<=[.!?;])\s+", normalize_contradiction(m)) if s.strip())
    first = {}
    for cat, kws in CATEGORY_KEYWORDS.items():
        pos = [m.start() for k in kws for m in [re.search(k, text)] if m]
        if pos:
            first[cat] = min(pos)
    taken = {n["service_categories"][0] for n in needs
             if isinstance(n["service_categories"], list) and n["service_categories"] and n["service_categories"][0] in first}
    changed = False
    for n in needs:
        cats = n["service_categories"] if isinstance(n["service_categories"], list) else []
        if len(cats) > 1 and any(c in first for c in cats) and not all(c in first for c in cats):
            n["service_categories"] = [c for c in cats if c in first]      # the categories the requests support
            changed = True
        cat = n["service_categories"][0] if isinstance(n["service_categories"], list) and n["service_categories"] else None
        if cat is None or cat in first:
            continue
        cands = sorted((pos, c) for c, pos in first.items() if c not in taken)
        if cands:
            n["service_categories"] = [cands[0][1]]
            taken.add(cands[0][1])
            changed = True
    # a second need nothing in the requests supports, next to one that is supported, was not asked for ("I'm a veteran
    # and I need food. I take the bus." read as food + Transportation): drop it rather than ask about it
    cat = lambda n: n["service_categories"][0] if isinstance(n["service_categories"], list) and n["service_categories"] else None
    kept = [n for n in needs if cat(n) in first]
    if len(needs) > 1 and kept and len(kept) < len(needs):
        needs[:] = kept
        changed = True
    return changed


def _time_patterns(hhmm: str) -> tuple:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", hhmm or "")
    if not m:
        return ()
    h, mm = int(m.group(1)), m.group(2)
    forms = {f"{h}:{mm}", f"{h % 12 or 12}:{mm}", f"{h:02d}:{mm}"}
    if mm == "00":
        forms |= {rf"{h % 12 or 12}\s*(am|pm|o'clock)", rf"{h}\s*(am|pm)"}
    return tuple(r"\b" + f + r"\b" for f in forms)


def ground_binding(state: SessionState, needs: list[dict]) -> bool:
    """Composite needs: a concrete intake-method / weekday / time value attached to need A must be supported by a
    sentence about need A (or both / neither); if every supporting sentence is about need B only, drop it from A."""
    sents = user_sentences(state)
    kws = []
    for n in needs:
        cat = n["service_categories"][0] if isinstance(n["service_categories"], list) and n["service_categories"] else ""
        kws.append(CATEGORY_KEYWORDS.get(cat, ()))
    if not all(kws):
        return False
    generic = re.compile(r"\b(both|either|each|all of|neither)\b")
    changed = False
    for i, n in enumerate(needs):
        mine, other = kws[i], kws[1 - i]
        checks = []
        if isinstance(n.get("intake_methods"), list):
            for v in n["intake_methods"]:
                pats = VALUE_LITERALS["intake_methods"].get(v)
                if pats:
                    checks.append(("intake_methods", pats))
        if isinstance(n.get("schedule"), dict) and n["schedule"].get("day") in VALUE_LITERALS["day"]:
            checks.append(("schedule", VALUE_LITERALS["day"][n["schedule"]["day"]]))
        if isinstance(n.get("schedule"), dict):
            for tk in ("start_time", "end_time", "time"):
                pats = _time_patterns(n["schedule"].get(tk, ""))
                if pats:
                    checks.append(("schedule_time", pats))
        for f, pats in checks:
            hits = [s for s in sents if any(re.search(p, s) for p in pats)]
            if not hits:
                continue
            if all(any(re.search(k, s) for k in other) and not any(re.search(k, s) for k in mine) and not generic.search(s) for s in hits):
                if f == "schedule_time":
                    if not isinstance(n["schedule"], dict):
                        continue
                    n["schedule"] = {k: v for k, v in n["schedule"].items() if k not in ("start_time", "end_time", "time")} or NONE
                    changed = True
                    continue
                n[f] = NONE if state.was_asked(n["need_id"], f) else UNKNOWN
                changed = True
    return changed


def drop_empty_needs(art: dict) -> bool:
    """A need without a service category next to one with a category is not a need the person named (the intake prompt
    creates a second need only for a second named service). Seen live with Qwen3-8B: after "Holy Cross Dr, Notre Dame,
    IN 46556" it added an empty need-2, and the location question came back for it."""
    needs = art["needs"]
    named = [n for n in needs if isinstance(n["service_categories"], list) and n["service_categories"]]
    if len(needs) > 1 and named and len(named) < len(needs):
        art["needs"] = named
        return True
    return False


def negative_fields(state: SessionState, answered: list[str] | None = None) -> set[str]:
    """Fields answered with "no preference" anywhere in the conversation: a person reply that states no preference to an
    agent question whose fields were recorded (or `answered`, for the latest reply in sessions saved before that)."""
    out: set[str] = set()
    asked: list[str] = []
    for m in state.messages:
        if m.get("kind") in NOT_SEARCH:       # a nutrition question in between does not answer the search question
            continue
        if m["role"] == "agent":
            asked = list(m.get("fields") or [])
        elif m["role"] == "person":
            if asked and states_no_preference(m["content"]):
                out |= set(asked)
            asked = []
    msgs = person_messages(state)
    if answered and msgs and states_no_preference(msgs[-1]):
        out |= set(answered)
    return out & set(FIELDS)


def _index_name(value: str, names) -> str | None:
    """The index's own name for a town the person said, read with the state left off ("SOUTH BEND INDIANA", "SOUTH BEND
    IN" -> "SOUTH BEND"); None when the index has no such town."""
    v = value.strip().upper()
    if v in names:
        return v
    v = re.sub(r"[\s,]+(INDIANA|IN)$", "", v).strip(" ,")
    return v if v in names else None


def check_intake_packet(state: SessionState, packet: Packet, vocab: Vocabulary, overrides: dict | None = None,
                        answered: list[str] | None = None) -> None:
    """(a) an empty container is 'none' only if the field was asked, else 'unknown'; a 'none' for an unasked field
    becomes 'unknown'; asked twice without an answer becomes 'none'; a plain "no / nothing / no preference" reply makes
    the fields of the question it answers (`answered`) 'none' where no value was read; (b) location, document,
    eligibility and time literals must appear in the person's own words; (c) category and need-binding grounding.
    Equal candidates are coalesced afterwards."""
    text, replies = person_text(state), replies_text(state)
    msgs = person_messages(state)
    negative = negative_fields(state, answered)
    merged = {}
    for c in packet.candidates:
        if c.is_unresolved:
            merged[c.key] = c
            continue
        art = copy.deepcopy(c.artifact)
        changed = drop_empty_needs(art)
        for n in art["needs"]:
            for f in FIELDS:
                was_asked = state.was_asked(n["need_id"], f)
                if n[f] == EMPTY:
                    n[f] = NONE if was_asked else UNKNOWN
                    changed = True
                if n[f] == UNKNOWN and state.times_asked(n["need_id"], f) >= 2:
                    n[f] = NONE   # asked twice and still nothing concrete: no constraint rather than a third question
                    changed = True
                elif n[f] == NONE and not was_asked and not said_none(f, text):
                    n[f] = UNKNOWN
                    changed = True
                if n[f] == UNKNOWN and f in negative and was_asked:
                    n[f] = NONE
                    changed = True
            loc = n["location"]
            if isinstance(loc, dict):
                kept = {}
                for k, vals in loc.items():
                    ok = [v for v in vals if re.search(r"\b" + re.escape(v.lower()) + r"\b", text)]
                    if k == "counties":   # "Riverton" (a city) must not become Riverton County: said as a county, or a known one
                        as_city = [v for v in ok if v not in vocab.counties and v in vocab.cities
                                   and not re.search(r"\b" + re.escape(v.lower()) + r"\s+county\b", text)]
                        ok = [v for v in ok if v in vocab.counties or re.search(r"\b" + re.escape(v.lower()) + r"\s+county\b", text)]
                        if as_city:
                            kept["cities"] = sorted(set(kept.get("cities", [])) | set(as_city))
                    if k == "cities" and vocab.cities:   # "South Bend, Indiana" is in their words but not a town in the index
                        ok = [c for c in (_index_name(v, vocab.cities) for v in ok) if c]
                    if ok:
                        kept[k] = sorted(set(kept.get(k, [])) | set(ok)) if k == "cities" else ok
                if kept != loc:
                    n["location"] = kept if kept else (recover_location(replies, vocab) or UNKNOWN)
                    changed = True
            elif loc == UNKNOWN and state.was_asked(n["need_id"], "location") or \
                    loc == NONE and state.was_asked(n["need_id"], "location") and "location" not in negative:
                rec = recover_location(replies, vocab)
                if rec:
                    n["location"] = rec
                    changed = True
            for f in ("available_documents", "eligibility"):
                if isinstance(n[f], list):
                    ev = art.get("evidence") or {}
                    ok = [v for v in n[f] if said_value(v, text, replies, ev.get(v))]
                    if ok != n[f]:
                        n[f] = ok if ok else (NONE if state.was_asked(n["need_id"], f) else UNKNOWN)
                        changed = True
            sch = n["schedule"]
            if isinstance(sch, dict):
                cleaned = {k: v for k, v in sch.items() if k not in ("time", "start_time", "end_time") or time_supported(v, text)}
                if cleaned.get("requires_24_hours") and not re.search(r"\b24\b|twenty[- ]four|around the clock|any time of day", text):
                    cleaned = {k: v for k, v in cleaned.items() if k != "requires_24_hours"}
                if "time" in cleaned:
                    for a, b in time_ranges(replies):
                        if cleaned["time"] == a:
                            cleaned = {k: v for k, v in cleaned.items() if k != "time"} | {"start_time": a, "end_time": b}
                            break
                # half a window left (the other end was misread and dropped above: "between 9:00 AM and 1:00 PM" read
                # as 09:00-12:00 by 1 of 5 readings, seen live): the range the person stated, so the readings agree
                if ("start_time" in cleaned) != ("end_time" in cleaned):
                    for a, b in time_ranges(text):
                        if cleaned.get("start_time") == a or cleaned.get("end_time") == b:
                            cleaned = cleaned | {"start_time": a, "end_time": b}
                            break
                if cleaned != sch:
                    n["schedule"] = cleaned if cleaned else UNKNOWN
                    changed = True
            for (need_id, f), action in (overrides or {}).items():
                if need_id in (n["need_id"], "*") and action is not None and n[f] != action:
                    n[f] = action
                    changed = True
        changed = ground_category(state, art["needs"]) or changed
        if len(art["needs"]) == 2:
            changed = ground_binding(state, art["needs"]) or changed
        if changed:
            c.key, c.artifact = canon_intake(art)
            c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))
    fill_missed_values(packet, text, negative)


def apply_profile_eligibility(packet: Packet, tags) -> None:
    """Saved account tags (senior, veteran, disability, ...) are eligibility the person has told us, so every reading gets
    them, joined with anything said in the conversation: the search then leaves out places they do not qualify for and
    the eligibility question is not asked. Not subject to the in-the-person's-words check: they were stated on the
    account page."""
    tags = sorted(set(tags or ()))
    if not tags:
        return
    if tags == ["none"]:                 # "None of these" saved: answers the question, adds no tag
        _answer_unknown(packet, "eligibility", "none")
        return
    merged = {}
    for c in packet.candidates:
        if not c.is_unresolved:
            art = copy.deepcopy(c.artifact)
            for n in art["needs"]:
                said = n["eligibility"] if isinstance(n["eligibility"], list) else []
                n["eligibility"] = sorted(set(said) | set(tags))
            c.key, c.artifact = canon_intake(art)
            c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))


def _answer_unknown(packet: Packet, field: str, value) -> None:
    """A saved answer for `field` where the conversation has not given one."""
    merged = {}
    for c in packet.candidates:
        if not c.is_unresolved:
            art, changed = copy.deepcopy(c.artifact), False
            for n in art["needs"]:
                if n.get(field) == UNKNOWN:
                    n[field], changed = value, True
            if changed:
                c.key, c.artifact = canon_intake(art)
                c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))


def apply_profile_documents(packet: Packet, documents) -> None:
    """The IDs and papers saved on the account page answer "Which documents can you bring?" when the conversation has
    not: a value read from the conversation stays (the person may not have them with them today)."""
    documents = sorted(set(documents or ()))
    if not documents:
        return
    if documents == ["none"]:            # "No documents" saved
        _answer_unknown(packet, "available_documents", "none")
        return
    merged = {}
    for c in packet.candidates:
        if not c.is_unresolved:
            art, changed = copy.deepcopy(c.artifact), False
            for n in art["needs"]:
                if n["available_documents"] == UNKNOWN:
                    n["available_documents"], changed = list(documents), True
            if changed:
                c.key, c.artifact = canon_intake(art)
                c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))


def chip_picks(state: SessionState) -> dict:
    """The tapped answers in this search ({"available_documents": [...] | "none", "eligibility": ...}), the latest per
    field (an edited answer is read again where it is)."""
    out: dict = {}
    for m in state.messages[state.search_since:]:
        if m["role"] == "person" and m.get("picks"):
            out.update(m["picks"])
    return out


def apply_picks(packet: Packet, picks: dict) -> None:
    """Tapped chips are exact: they set those fields on every reading, whatever the model made of the words."""
    if not picks:
        return
    merged = {}
    for c in packet.candidates:
        if not c.is_unresolved:
            art = copy.deepcopy(c.artifact)
            for n in art["needs"]:
                for f, v in picks.items():
                    n[f] = NONE if v == "none" else sorted(v)
            c.key, c.artifact = canon_intake(art)
            c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))


def _said(f: str, value, text: str) -> bool:
    """Every concrete value left after the checks above is in the person's words, except intake methods: check those."""
    if f != "intake_methods":
        return True
    pats = VALUE_LITERALS["intake_methods"]
    return isinstance(value, list) and all(m in pats and any(re.search(p, text) for p in pats[m]) for m in value)


def fill_missed_values(packet: Packet, text: str, said_no_preference: set[str] = frozenset()) -> None:
    """A draft that reports "unknown" where another draft read a value the person did say has missed it, not read the
    conversation differently (seen live: 2 of 5 drafts ignored "I can walk in, and I have a photo ID", and when the
    greedy draft was one of them the same question came back). Fill the gap with the best-supported value, so such
    drafts coalesce with the complete reading. Disagreements between two real values are left for the controller.
    A "none" counts as missed too unless the person said "no preference" to a question about that field
    (`said_no_preference`): seen live, one draft read "2 none" (about documents and situation) as "no location limit"
    after the person had said "south bend", and the location question came back."""
    resolved = [c for c in packet.candidates if not c.is_unresolved]
    if len(resolved) < 2:
        return
    best: dict = {}
    for c in sorted(resolved, key=lambda c: -c.weight):
        for n in c.artifact["needs"]:
            for f in FIELDS:
                v = n[f]
                if v not in (UNKNOWN, EMPTY, NONE) and _said(f, v, text):
                    best.setdefault((n["need_id"], json.dumps(n["service_categories"]), f), v)
    if not best:
        return
    merged = {}
    for c in packet.candidates:
        if not c.is_unresolved:
            art, changed = copy.deepcopy(c.artifact), False
            for n in art["needs"]:
                for f in FIELDS:
                    v = best.get((n["need_id"], json.dumps(n["service_categories"]), f))
                    if v is not None and (n[f] == UNKNOWN or (n[f] == NONE and f not in said_no_preference)):
                        n[f], changed = copy.deepcopy(v), True
            if changed:
                c.key, c.artifact = canon_intake(art)
                c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))


def keep_earlier_values(packet: Packet, previous: dict | None, answered: list[str] | None = None, latest: str = "") -> None:
    """A value read on an earlier turn stays when a new reading says "unknown" for a field the last question did not
    ask about: seen live, all five drafts forgot "Saturday" once the person answered "no preference" to the documents
    question, and "When can you go?" came back. A real change ("any day", "Sunday") reads as a value or "none", not
    "unknown", so it still replaces the old value. `previous`: the last turn's joint packet (none after an edit)."""
    if not previous:
        return
    try:
        old_needs = Packet.from_dict(previous).greedy.artifact["needs"]
    except Exception:
        return
    asked = set(answered or [])
    if latest and ANY_DAY.search(latest):        # "any day works", said without being asked: the old day goes
        asked.add("schedule")
    old = {(n["need_id"], json.dumps(n["service_categories"])): n for n in old_needs}
    merged = {}
    for c in packet.candidates:
        if not c.is_unresolved:
            art, changed = copy.deepcopy(c.artifact), False
            for n in art["needs"]:
                was = old.get((n["need_id"], json.dumps(n["service_categories"])))
                for f in FIELDS:
                    if was is not None and f not in asked and f != "service_categories" and n[f] == UNKNOWN \
                            and was[f] not in (UNKNOWN, EMPTY, NONE):
                        n[f], changed = copy.deepcopy(was[f]), True
            if changed:
                c.key, c.artifact = canon_intake(art)
                c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))


def apply_visit_date(packet: Packet, day: str, force: bool) -> None:
    """The day picked in the app's calendar (core/visit.py) is exact, like a tapped chip. `force`: this message came
    with the pick, so it sets that weekday on every reading, keeping any time read from the words; on later messages it
    only fills a day still unknown, and a different day typed since is kept (the search then treats it as usual)."""
    merged = {}
    for c in packet.candidates:
        if not c.is_unresolved:
            art, changed = copy.deepcopy(c.artifact), False
            for n in art["needs"]:
                sch = n["schedule"]
                if isinstance(sch, dict) and sch.get("requires_24_hours"):
                    continue
                if force or sch == UNKNOWN:
                    new = {**({k: v for k, v in sch.items() if k != "day"} if isinstance(sch, dict) else {}), "day": day}
                    if new != sch:
                        n["schedule"], changed = new, True
            if changed:
                c.key, c.artifact = canon_intake(art)
                c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))


ANY_DAY = re.compile(r"\b(any ?day|any ?time|whenever|any day works|doesn'?t matter when)\b", re.I)


def apply_any_day(packet: Packet, text: str) -> None:
    """"walk in, any day" said in this search answers the schedule: no day limit. Read as unknown it was asked again
    (seen live, after "I need food today": the model saw the two days disagree). A day the model did read stays."""
    if not ANY_DAY.search(text or ""):
        return
    merged = {}
    for c in packet.candidates:
        if not c.is_unresolved:
            art, changed = copy.deepcopy(c.artifact), False
            for n in art["needs"]:
                if n["schedule"] == UNKNOWN:
                    n["schedule"], changed = NONE, True
            if changed:
                c.key, c.artifact = canon_intake(art)
                c.text = render_intake(c.artifact)
        merge_into(merged, c)
    packet.candidates = sort_candidates(list(merged.values()))


