"""Conditions read from the person's own words: word lists and typos first, a closed-set model call only when those
find nothing, and the answer saying what it checked against, with "Check it for … instead" to change it."""
import dataclasses
import json

import pytest

from foodpath.adapters.llm_fake import GENERAL_REPLY, FakeLLM
from foodpath.adapters.nutrition_files import load_qa
from foodpath.core.config import EngineConfig
from foodpath.core.models import AnswerEvent, LLMRequest, QuestionEvent, SessionState, StateEvent, StatusEvent
from foodpath.core.nutrition_qa import conditions as NC
from foodpath.core.turn import handle_turn
from tests.conftest import make_deps

KB = load_qa()


class ReaderLLM(FakeLLM):
    """FakeLLM plus a condition reader answering from a phrase -> reading table."""
    def __init__(self, table: dict):
        super().__init__()
        self.table = table

    def _text(self, req: LLMRequest, draw: int) -> str:
        if req.role != "nutrition_conditions":
            return super()._text(req, draw)
        self.calls.append((req.role, req.purpose))
        msg = req.messages[-1]["content"].split("Message: ", 1)[-1]
        for phrase, (ids, other) in self.table.items():
            if phrase in msg.lower():
                return json.dumps({"conditions": ids, "other": other, "said": [phrase]})
        return '{"conditions": [], "other": [], "said": []}'


def test_only_the_rules_ids_and_real_words_are_kept():
    raw = '{"conditions": ["diabetes", "cancer_diet"], "other": ["gout!!", "' + "x" * 60 + '"], "said": ["my sugar", "made up"]}'
    assert NC.parse_reader(raw, KB, "my sugar runs high") == (["diabetes"], ["gout"], ["my sugar"], [])
    assert NC.parse_reader("not json", KB, "hi") == ([], [], [], [])


async def test_the_model_is_asked_only_when_the_words_find_nothing_about_the_person():
    llm = ReaderLLM({"my sugar runs high": (["diabetes"], [])})
    ask = lambda m: _ask(llm, m)   # noqa: E731
    assert await NC.read_conditions("I have diabetes", KB, ask) == (["diabetes"], [], [], [])      # words: no call
    assert await NC.read_conditions("can I have chili?", KB, ask) == ([], [], [], [])              # a question, not about me
    assert not llm.calls
    assert await NC.read_conditions("my sugar runs high", KB, ask) == (["diabetes"], [], ["my sugar runs high"], [])
    assert len(llm.calls) == 1


async def _ask(llm, messages):
    return (await llm.complete(LLMRequest(role="nutrition_conditions", messages=messages))).text


async def _say(st, text, deps):
    evs = [e async for e in handle_turn(st, text, deps, EngineConfig())]
    return next(e for e in evs if not isinstance(e, (StatusEvent, StateEvent)))


async def test_conditions_in_other_words_are_checked_shown_and_changed(sites):
    llm = ReaderLLM({"my sugar runs high": (["diabetes"], []), "kinda big": (["obesity"], [])})
    deps = dataclasses.replace(make_deps(sites, llm), nutrition_qa=KB)
    st = SessionState.new("c1")
    q = await _say(st, "Can I have peanut butter? my sugar runs high", deps)
    assert isinstance(q, AnswerEvent) and "peanut" in q.text.lower()                 # the condition words aren't a food
    assert [c["id"] for c in q.conditions] == ["diabetes"] and any(o["id"] == "none" for o in q.condition_options)
    more = await _say(st, "I'm also kinda big", deps)                                # the model reads it; same food again
    assert isinstance(more, AnswerEvent) and [c["id"] for c in more.conditions] == ["diabetes", "obesity"]
    other = await _say(st, "Check it for High blood pressure instead", deps)          # the change button: replaces them
    assert [c["id"] for c in other.conditions] == ["hypertension"] and "peanut" in other.text.lower()
    none = await _say(st, "Check it for none of these instead", deps)
    assert isinstance(none, (AnswerEvent, QuestionEvent)) and not getattr(none, "conditions", [])


async def test_a_search_answer_is_left_to_the_search(sites):
    """While the search waits for an answer, "I'm diabetic" answers its situation question, not the nutrition one."""
    llm = ReaderLLM({})
    deps = dataclasses.replace(make_deps(sites, llm), nutrition_qa=KB)
    st = SessionState.new("c2")
    await _say(st, "Is peanut butter ok with diabetes?", deps)
    ask = await _say(st, "I need food in Maple County", deps)
    assert isinstance(ask, QuestionEvent) and ask.qid != "nutrition_condition"
    reply = await _say(st, "I'm a senior", deps)
    assert not isinstance(reply, AnswerEvent)


def _list_deps(sites):
    from foodpath.adapters.nutrition_files import load
    return dataclasses.replace(make_deps(sites, ReaderLLM({})), nutrition_qa=KB, nutrition=load())


async def test_what_should_i_eat_is_answered_with_two_lists(sites):
    deps, st = _list_deps(sites), SessionState.new("l1")
    a = await _say(st, "I have diabetes, what should I eat?", deps)
    assert isinstance(a, AnswerEvent) and "Recommended:" in a.text and "Not recommended, or go easy on:" in a.text
    assert "100% juice" in a.text and [c["id"] for c in a.conditions] == ["diabetes"]
    other = await _say(st, "Check it for High blood pressure instead", deps)       # Change works on lists too
    assert "salt" in other.text and [c["id"] for c in other.conditions] == ["hypertension"]


async def test_feelings_are_not_foods_and_a_crisis_gets_support_not_a_list(sites):
    deps = _list_deps(sites)
    a = await _say(SessionState.new("l2"), "i feel unhappy recently, what should i eat.", deps)
    assert "couldn't find" not in a.text and "Recommended:" in a.text and "Food can't fix low mood" in a.text
    assert not a.conditions and a.condition_options                                  # general: offered to tailor it
    c = await _say(SessionState.new("l3"), "I feel hopeless and dont want to live, what should i eat", deps)
    assert "988" in c.text and "Recommended:" not in c.text and not c.condition_options


async def test_a_condition_the_rules_do_not_cover_says_so(sites):
    a = await _say(SessionState.new("l4"), "I have gout, what should I avoid?", _list_deps(sites))
    assert "I can't advise on gout" in a.text and a.conditions == [{"id": "other:gout", "label": "Gout (not covered)"}]


async def test_only_a_food_search_asks_for_the_starting_point(sites):
    """The app sends ask_start: a nutrition question is answered without one, a search asks for it first (no model)."""
    llm = ReaderLLM({})
    deps = dataclasses.replace(make_deps(sites, llm), nutrition_qa=KB)
    st = SessionState.new("s1")
    say = lambda text: _first(handle_turn(st, text, deps, EngineConfig(), ask_start=True))   # noqa: E731
    a = await say("Is peanut butter ok with diabetes?")
    assert isinstance(a, AnswerEvent)
    calls = len(llm.calls)
    q = await say("I need food today")
    # the answer's "Find a food pantry near me" button: read in code (no model), and no search step (intake, receivers)
    # before there is a starting point
    assert isinstance(q, QuestionEvent) and q.qid == "start" and llm.calls[calls:] == []


async def _first(events):
    return next(e for e in [e async for e in events] if not isinstance(e, (StatusEvent, StateEvent)))


class RouterLLM(FakeLLM):
    """FakeLLM whose message reader answers from a message -> reading table (as the real model's JSON)."""
    def __init__(self, table: dict):
        super().__init__()
        self.table = table

    def _text(self, req: LLMRequest, draw: int) -> str:
        if req.role != "reader":
            return super()._text(req, draw)
        self.calls.append((req.role, req.purpose))
        msg = req.messages[-1]["content"].rsplit("Message: ", 1)[-1]
        return json.dumps(self.table.get(msg, {"route": "food_search"}))


def _router_deps(sites, table):
    from foodpath.adapters.nutrition_files import load
    return dataclasses.replace(make_deps(sites, RouterLLM(table)), nutrition_qa=KB, nutrition=load())


async def test_the_reader_sorts_messages_and_code_checks_what_it_read(sites):
    deps = _router_deps(sites, {
        "i also have high bloodpressure, can i have peanutes":
            {"route": "food_check", "conditions": ["hypertension"], "foods": ["peanuts", "unicorn steak"], "said": ["high bloodpressure"]},
        "my sugar is all over the place, what should I buy": {"route": "food_list", "conditions": ["diabetes"], "said": ["my sugar"]},
        "how many units of insulin": {"route": "food_check", "foods": []},
        "I'm thinking about ending it all": {"route": "other"},
        "what is a good recipe for dinner": {"route": "food_list", "conditions": ["diabetes"], "said": ["what is a good recipe for dinner"]},
    })
    st = SessionState.new("r1")
    a = await _say(st, "i also have high bloodpressure, can i have peanutes", deps)
    assert isinstance(a, AnswerEvent) and "peanut" in a.text.lower() and "unicorn" not in a.text.lower()   # not in the food data
    assert [c["id"] for c in a.conditions] == ["hypertension"]
    b = await _say(SessionState.new("r2"), "my sugar is all over the place, what should I buy", deps)
    assert "Recommended:" in b.text and [c["id"] for c in b.conditions] == ["diabetes"]
    m = await _say(SessionState.new("r3"), "how many units of insulin", deps)      # medicine words: the referral, whatever
    assert m.question_type == "medical" and "doctor" in m.text
    c = await _say(SessionState.new("r4"), "I'm thinking about ending it all", deps)   # crisis words win over "other"
    assert c.question_type == "crisis" and "988" in c.text
    w = await _say(SessionState.new("r5"), "what is a good recipe for dinner", deps)                # "said" is the whole message: no condition
    assert not w.conditions


async def test_a_condition_mid_search_answers_the_search(sites):
    deps = _router_deps(sites, {"I'm diabetic": {"route": "condition_only", "conditions": ["diabetes"], "said": ["diabetic"]}})
    st = SessionState.new("r6")
    q = await _say(st, "I need food in Maple County", deps)
    assert isinstance(q, QuestionEvent) and q.qid != "start"
    nxt = await _say(st, "I'm diabetic", deps)
    assert not isinstance(nxt, AnswerEvent)              # the search's question was being answered, not a nutrition one


def test_the_example_messages_are_labelled_with_what_the_reader_can_return():
    """tests/data/message_reader_cases.jsonl (measured with scripts/eval_reader.py): routes, ids and context kinds exist."""
    from foodpath.core.engine import reader as RD
    path = __import__("pathlib").Path(__file__).resolve().parent.parent / "data" / "message_reader_cases.jsonl"
    cases = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    assert len(cases) >= 100 and {c["route"] for c in cases} == set(RD.ROUTES)
    for c in cases:
        assert set(c.get("cond", [])) <= set(KB.requirements), c
        assert c.get("ctx_kind", "") in ("", *RD.CONTEXT_KINDS), c


async def test_what_about_another_food_is_that_food_not_the_last_one_again(sites):
    """Seen live: "what about soda" after an answer on beans answered beans again (read as the Change button)."""
    deps = _router_deps(sites, {
        "Can I eat beans with diabetes?": {"route": "food_check", "conditions": ["diabetes"], "foods": ["beans"], "said": ["diabetes"]},
        "what about soda": {"route": "food_check", "foods": ["soda"]},
        "what about high blood pressure": {"route": "condition_only", "conditions": ["hypertension"], "said": ["high blood pressure"]}})
    st = SessionState.new("w1")
    await _say(st, "Can I eat beans with diabetes?", deps)
    soda = await _say(st, "what about soda", deps)
    assert isinstance(soda, AnswerEvent) and "bean" not in soda.text.lower() and ("soda" in soda.text.lower() or "soft drink" in soda.text.lower())
    bp = await _say(st, "what about high blood pressure", deps)        # a condition: the last food (soda) against it too
    assert [c["id"] for c in bp.conditions] == ["diabetes", "hypertension"]


async def test_the_lists_find_a_pantry_button_starts_the_search(sites):
    """Seen live: after a list, "Find a food pantry near me" (it sends "I need food today") gave the same list again: the
    model read food_search but also "diabetes" from the whole message, and that was taken as a change of condition."""
    deps = _router_deps(sites, {
        "I have diabetes, what should I eat?": {"route": "food_list", "conditions": ["diabetes"], "said": ["I have diabetes"]},
        "I need food today": {"route": "food_search", "conditions": ["diabetes"], "foods": ["beans"], "said": ["I need food today"]}})
    st = SessionState.new("b1")
    first = await _say(st, "I have diabetes, what should I eat?", deps)
    assert "Recommended:" in first.text
    nxt = await _say(st, "I need food today", deps)
    assert not isinstance(nxt, AnswerEvent)              # the search's first question (or the starting point), not the list


async def test_a_new_search_starts_clean_and_keeps_the_confirmed_conditions(sites):
    """The model says the person starts a new search: what the last one asked and found is dropped, only messages from
    here are read, and the conditions confirmed for nutrition answers go to the plan's guide."""
    deps = _router_deps(sites, {
        "I need food in Maple County": {"route": "food_search", "new_search": True},
        "walk in": {"route": "food_search", "new_search": False},
        "I have diabetes, what should I eat?": {"route": "food_list", "conditions": ["diabetes"], "said": ["I have diabetes"]},
        "I need food in Cedar County": {"route": "food_search", "new_search": True},
    })
    st = SessionState.new("n1")
    await _say(st, "I need food in Maple County", deps)
    await _say(st, "walk in", deps)                           # answers the search: the same search goes on
    assert st.search_since == 0 and st.asked
    await _say(st, "I have diabetes, what should I eat?", deps)
    before = len(st.messages)
    q = await _say(st, "I need food in Cedar County", deps)   # a new search, from this message
    assert st.search_since == before and isinstance(q, QuestionEvent)
    from foodpath.core.engine import grounding as G
    assert G.person_messages(st) == ["I need food in Cedar County"]         # Maple County and "walk in" are not read again
    assert st.nq_conditions["known"] == ["diabetes"]


async def test_the_new_searchs_plan_guide_is_picked_for_the_confirmed_conditions(sites):
    from foodpath.core.models import PlanEvent
    deps = _router_deps(sites, {
        "I have diabetes, what should I eat?": {"route": "food_list", "conditions": ["diabetes"], "said": ["I have diabetes"]},
        "I need food for my family": {"route": "food_search", "new_search": True}})
    st = SessionState.new("n2")
    await _say(st, "I have diabetes, what should I eat?", deps)
    out = None
    offer = await _say(st, "I need food for my family", deps)
    # nutrition Q&A never starts the search by itself: it asks first (nutrition_offer), and the person's choice does
    assert isinstance(offer, QuestionEvent) and offer.qid == "nutrition_offer" and "food help" in offer.text
    out = None
    for m in ("Find a food pantry near me", "Maple County", "Wednesday, I can walk in", "no preference"):
        out = await _say(st, m, deps)
    assert isinstance(out, PlanEvent)
    guides = [i.guide for i in out.plan.items if getattr(i, "guide", None)]
    assert guides and all("Diabetes" in g["basis"]["conditions"] for g in guides)       # "Groceries for low-sugar meals"


# ----- nutrition Q&A never starts the food search by itself -----
NO_KITCHEN = "i have a few foods but no kitchen or refrigerator, how should i eat them"
OATMEAL = {"route": "food_check", "conditions": ["diabetes"], "foods": ["oatmeal"], "said": ["diabetes"]}


async def test_after_a_nutrition_answer_a_misread_question_is_still_answered_not_searched(sites):
    """Seen live (cloud, 2026-11-15): after the oatmeal answer the model read this question as a new food search (copying
    "my sugar runs high" and "oatmeal" from its examples) and the app asked "Where are you starting from?"."""
    deps = _router_deps(sites, {"is oatmeal good for diabetes": OATMEAL,
                                NO_KITCHEN: {"route": "food_search", "conditions": ["diabetes"], "foods": ["oatmeal"],
                                             "said": ["my sugar runs high"], "new_search": True}})
    st = SessionState.new("k1")
    assert isinstance(await _say(st, "is oatmeal good for diabetes", deps), AnswerEvent)
    out = await _say(st, NO_KITCHEN, deps)
    assert isinstance(out, AnswerEvent), out
    assert "without a kitchen or a fridge" in out.text.lower()
    take = out.text.split("Recommended:")[1].split("Left out")[0]
    assert "Rice" not in take and "Pasta" not in take and "Milk" not in take and "Canned beans" in take
    assert "Left out:" in out.text and "rice and grains (needs cooking)" in out.text and "milk (needs a fridge)" in out.text
    assert "straight from the can" in out.text and "within 2 hours" in out.text
    assert st.search_since == 0 and st.joint is None and not any(r == "intake" for r, _ in deps.llm.calls)


async def test_after_a_list_answer_the_no_kitchen_question_gets_a_list_without_cooking(sites):
    deps = _router_deps(sites, {"what should I eat with high blood pressure": {"route": "food_list", "conditions": ["hypertension"],
                                                                                "said": ["high blood pressure"]},
                                NO_KITCHEN: {"route": "food_list"}})
    st = SessionState.new("k2")
    first = await _say(st, "what should I eat with high blood pressure", deps)
    out = await _say(st, NO_KITCHEN, deps)
    assert isinstance(out, AnswerEvent) and out.text != first.text
    assert "for high blood pressure, without a kitchen or a fridge" in out.text.lower()
    assert "Rice" not in out.text.split("Recommended:")[1].split("Left out")[0]


async def test_a_message_it_cannot_place_gets_an_offer_never_the_search(sites):
    deps = _router_deps(sites, {"is oatmeal good for diabetes": OATMEAL, "purple monkey dishwasher": {"route": "other"},
                                "and the other thing": {"route": "food_search", "new_search": False}})
    st = SessionState.new("k3")
    await _say(st, "is oatmeal good for diabetes", deps)
    for m, text in (("purple monkey dishwasher", GENERAL_REPLY), ("and the other thing", KB.texts["offer_unclear"])):
        q = await _say(st, m, deps)
        assert isinstance(q, QuestionEvent) and q.qid == "nutrition_offer", m
        assert q.text == text, m
        assert [o["id"] for o in q.options] == ["pantry_search", "nutrition_ask"]
        a = await _say(st, "Ask a nutrition question", deps)     # keep asking: the intro, still no search
        assert isinstance(a, AnswerEvent) and a.text == KB.texts["intro"] and st.pending is None
    assert st.search_since == 0 and not any(r == "intake" for r, _ in deps.llm.calls)


async def test_the_offer_starts_the_search_only_when_chosen(sites):
    deps = _router_deps(sites, {"is oatmeal good for diabetes": OATMEAL, "purple monkey dishwasher": {"route": "other"}})
    st = SessionState.new("k4")
    await _say(st, "is oatmeal good for diabetes", deps)
    await _say(st, "purple monkey dishwasher", deps)
    out = await _say(st, "yes please", deps)
    assert isinstance(out, QuestionEvent) and out.qid != "nutrition_offer" and "where" in out.text.lower()    # the search starts
    assert any(r == "intake" for r, _ in deps.llm.calls)


async def test_a_longer_reply_to_the_offer_is_read_as_a_new_question(sites):
    deps = _router_deps(sites, {"is oatmeal good for diabetes": OATMEAL, "purple monkey dishwasher": {"route": "other"},
                                "no, I mean what can I eat without a fridge": {"route": "food_list"}})
    st = SessionState.new("k5")
    await _say(st, "is oatmeal good for diabetes", deps)
    await _say(st, "purple monkey dishwasher", deps)
    out = await _say(st, "no, I mean what can I eat without a fridge", deps)
    assert isinstance(out, AnswerEvent) and "without a fridge" in out.text.lower() and st.search_since == 0


async def test_with_the_model_down_nutrition_qa_still_never_searches(sites):
    llm = ReaderLLM({})                 # the reader's answer is unusable: the word lists decide
    deps = dataclasses.replace(make_deps(sites, llm), nutrition_qa=KB)
    st = SessionState.new("k6")
    assert isinstance(await _say(st, "Is peanut butter ok with diabetes?", deps), AnswerEvent)
    q = await _say(st, "Maple County", deps)
    assert isinstance(q, QuestionEvent) and q.qid == "nutrition_offer" and st.search_since == 0


@pytest.mark.parametrize("text,flags", [
    (NO_KITCHEN, ["no_kitchen", "no_refrigeration"]), ("I don't have a fridge", ["no_refrigeration"]),
    ("no kitchen, fridge or can opener", ["no_kitchen", "no_refrigeration", "no_can_opener"]), ("I can't cook", ["no_kitchen"]),
    ("I have a kitchen but no fridge", ["no_refrigeration"]), ("sin cocina ni nevera", ["no_kitchen", "no_refrigeration"]),
    ("is rice ok with diabetes", []), ("no preference", []), ("I have no idea what to cook", [])])
def test_living_limits_are_read_from_the_question(text, flags):
    from foodpath.core.nutrition_qa.text import stated_living
    assert stated_living([text]) == flags


# ---- neither a search nor a nutrition question: a plain model reply, then the two features (core/general.py) ----
async def test_a_message_that_is_neither_gets_a_general_reply_and_the_two_choices(sites):
    deps = _router_deps(sites, {"hi, what's the weather like?": {"route": "other"}})
    st = SessionState.new("g1")
    evs = [e async for e in handle_turn(st, "hi, what's the weather like?", deps, EngineConfig(), ask_start=True)]
    q = next(e for e in evs if not isinstance(e, (StatusEvent, StateEvent)))
    assert isinstance(q, QuestionEvent) and q.qid == "nutrition_offer" and q.text == GENERAL_REPLY   # not "where are you?"
    assert [o["id"] for o in q.options] == ["pantry_search", "nutrition_ask"]
    assert [r for r, _ in deps.llm.calls] == ["reader", "general"]
    assert st.messages[-1]["kind"] == "general" and st.search_since == 0
    from foodpath.core.engine import grounding as G
    assert G.person_messages(st) == []                       # neither message is search evidence
    out = await _say(st, "Find a food pantry near me", deps)  # the button starts the search
    assert isinstance(out, QuestionEvent) and out.qid != "nutrition_offer"
    assert any(r == "intake" for r, _ in deps.llm.calls)


async def test_after_a_general_reply_a_nutrition_question_is_answered(sites):
    deps = _router_deps(sites, {"thanks!": {"route": "other"}, "is oatmeal good for diabetes": OATMEAL})
    st = SessionState.new("g2")
    assert (await _say(st, "thanks!", deps)).text == GENERAL_REPLY
    a = await _say(st, "is oatmeal good for diabetes", deps)
    assert isinstance(a, AnswerEvent) and "oat" in a.text.lower()


async def test_the_general_prompt_names_both_features_and_the_language(sites):
    from foodpath.core import general as GN
    msgs = GN.prompt("¿qué hora es?", [{"role": "agent", "content": "Here is your plan."}], "es")
    assert "Find food" in msgs[0]["content"] and "nutrition" in msgs[0]["content"] and "Reply in Spanish" in msgs[0]["content"]
    assert "App: Here is your plan." in msgs[1]["content"] and msgs[1]["content"].endswith("¿qué hora es?")
    assert GN.clean("<think>x</think> **Hi** there.") == "Hi there."
    assert GN.clean("") is None and GN.clean("x" * 2000) is None


async def test_a_failed_general_reply_falls_back_to_the_fixed_text(sites):
    deps = _router_deps(sites, {"purple monkey dishwasher": {"route": "other"}})
    real = deps.llm._text
    deps.llm._text = lambda req, draw: "" if req.role == "general" else real(req, draw)
    q = await _say(SessionState.new("g3"), "purple monkey dishwasher", deps)
    assert q.qid == "nutrition_offer" and q.text == KB.texts["offer_unclear"]


async def test_a_reply_to_a_search_question_is_never_sent_to_the_general_reply(sites):
    deps = _router_deps(sites, {"I need food today in South Bend": {"route": "food_search", "new_search": True},
                                "whatever works": {"route": "other"}})
    st = SessionState.new("g4")
    q = await _say(st, "I need food today in South Bend", deps)
    assert isinstance(q, QuestionEvent) and (st.pending or {}).get("kind") in ("clarify", "travel", "mode", "cook", "category")
    await _say(st, "whatever works", deps)
    assert not any(r == "general" for r, _ in deps.llm.calls)
