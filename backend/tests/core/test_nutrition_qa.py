"""Nutrition Q&A (core/nutrition_qa): the spec's acceptance criteria, then the chat integration in handle_turn."""
from __future__ import annotations

import dataclasses
import json
import re

import pytest

from foodpath.adapters.llm_fake import FakeLLM
from foodpath.adapters.nutrition_files import DATA, load_qa
from foodpath.core.config import EngineConfig
from foodpath.core.models import AnswerEvent, LLMResult, QuestionEvent, SessionState, StateEvent, StatusEvent
from foodpath.core.engine.grounding import conversation_text, person_messages
from foodpath.core.nutrition_qa.graph import build_graph, check_suitability, linearize, prune
from foodpath.core.nutrition_qa.link import link_food
from foodpath.core.nutrition_qa.service import answer_nutrition_question
from foodpath.core.nutrition_qa.text import is_nutrition_question, stated_conditions
from foodpath.core.nutrition_qa.types import Food, Triple
from foodpath.core.turn import handle_turn
from tests.conftest import make_deps

KB = load_qa()
CFG = EngineConfig()


class ScriptedLLM:
    """Returns one fixed reply (or raises) for the phrasing call, and records every call."""

    def __init__(self, reply: str | None = None, fail: bool = False):
        self.reply, self.fail, self.calls = reply, fail, []

    async def complete(self, req):
        self.calls.append(req)
        if self.fail:
            raise ConnectionError("endpoint down")
        return LLMResult(text=self.reply or "", tokens_in=100, tokens_out=30)

    async def sample(self, req, n):
        return [await self.complete(req)]


async def ask(question: str, llm=None, history=(), eaten=(), allergies=None):
    known, unknown = stated_conditions([*history, question], KB)
    return await answer_nutrition_question(question, KB, known, unknown, "en", llm if llm is not None else FakeLLM(), eaten=eaten,
                                           allergies=allergies)


def kb_with(**tags_by_name):
    """KB whose foods are synthetic: name -> tags (all nutrients 0 except what the tags need)."""
    foods = {}
    for i, (name, tags) in enumerate(tags_by_name.items()):
        n = {k: (t["high"] + 1 if f"high_{k}" in tags else 0.0) for k, t in KB.thresholds.items()}
        foods[f"9{i}"] = Food(f"9{i}", name, n, frozenset(tags), None)
    return dataclasses.replace(KB, foods=foods)


# ----- rule fixtures -----
def test_rule_fixtures_load_idempotently_and_cite_sources():
    assert load_qa() is KB and load_qa.__wrapped__().requirements == KB.requirements
    rules = json.loads((DATA / "qa_rules.json").read_text())
    assert all(row["source"] for row in rules["thresholds"].values())
    assert all(row["source"] and row["requires"] for row in rules["requirements"].values())
    health = json.loads((DATA / "health_rules.json").read_text())["thresholds"]       # the pantry guide uses the same cut-offs
    assert {k: (v["low"], v["high"]) for k, v in rules["thresholds"].items()} == {k: (v["low"], v["high"]) for k, v in health.items()}
    text = json.dumps(rules["requirements"]).lower()
    assert "opioid" not in text and not {"bmi", "glucose", "blood_pressure"} & set(rules["thresholds"])
    assert all(t.split("_", 1)[1] in KB.thresholds for r in KB.requirements.values() for t in r["requires"])


# ----- prune -----
def test_prune_keeps_exactly_the_food_tag_condition_path():
    kb = kb_with(Bruschetta={"high_sodium", "high_carb", "low_sugar"})
    p = prune(build_graph("90", ["hypertension"], kb), kb)
    nodes = {n for t in p.triples for n in (t.head, t.tail)}
    assert nodes == {"user", "hypertension", "Bruschetta", "high_sodium"} and p.nodes_after == 4 and p.nodes_before > 4
    assert [(t.head, t.relation, t.tail) for t in p.triples] == [
        ("user", "has", "hypertension"), ("Bruschetta", "belongs to", "high_sodium"), ("hypertension", "contradict", "high_sodium")]


def test_prune_keeps_only_user_and_food_when_no_tag_is_relevant():
    kb = kb_with(Apple={"low_fiber"})
    p = prune(build_graph("90", ["hypertension"], kb), kb)
    assert p.triples == [] and p.nodes_after == 2


def test_prune_keeps_a_named_category():
    l = link_food("canned chili", KB)
    g = build_graph(l.resolved, ["diabetes"], KB, l.category)
    cat = [n for n in g.nodes if n.startswith("category: ")]
    p = prune(g, KB, cat)
    assert cat and any(t.relation == "in category" and t.tail == cat[0] for t in p.triples)


def test_linearized_facts_carry_amount_and_threshold():
    l = link_food("bruschetta", KB)
    lines = linearize(prune(build_graph(l.resolved, ["hypertension"], KB), KB), KB)
    assert any(re.search(r"\(Bruschetta, belongs to, high_sodium\) \[\d+ mg of sodium per 100 g, above the 200 mg high mark\]", ln)
               for ln in lines)


# ----- verdicts, all through check_suitability -----
@pytest.mark.parametrize("tags,conditions,verdict", [
    ({"low_sodium"}, ["hypertension"], "good_fit"),
    ({"high_sodium"}, ["hypertension"], "not_recommended"),
    ({"high_sugar", "low_carb"}, ["diabetes"], "mixed"),
    ({"low_fiber"}, ["hypertension"], "no_specific_concern"),
    ({"low_carb"}, ["diabetes"], "no_specific_concern"),        # sugar between the marks: only partly met, never "good fit"
])
def test_each_verdict(tags, conditions, verdict):
    kb = kb_with(Food=tags)
    assert check_suitability(prune(build_graph("90", conditions, kb), kb).triples) == verdict


async def test_soft_drink_is_not_a_good_fit_for_diabetes():
    r = await ask("can I drink soda with diabetes?")
    assert r.verdict != "good_fit" and "only partly" in r.answer


def test_check_suitability_rule():
    t = lambda rel: Triple("t", "c", rel, "x")       # noqa: E731
    assert check_suitability([t("match"), t("contradict")]) == "mixed"
    assert check_suitability([t("match")]) == "good_fit" and check_suitability([]) == "no_specific_concern"


# ----- linking -----
def test_ambiguous_mentions_return_candidates_and_are_never_guessed():
    l = link_food("chili", KB)
    assert l.resolved is None and len(l.candidates) >= 2


@pytest.mark.parametrize("mention,expected", [("bruschetta", "Bruschetta"), ("peanut butter", "Peanut butter"),
                                              ("white rice", "Rice, white"), ("soda", "Soft drink"), ("apples", "Apple, raw"),
                                              ("mac and cheese", "Macaroni or noodles with cheese")])
def test_clear_mentions_link_to_fndds(mention, expected):
    l = link_food(mention, KB)
    assert l.resolved and KB.foods[l.resolved].desc.startswith(expected)


async def test_unknown_food_says_it_is_not_in_the_data():
    llm = FakeLLM()
    r = await ask("is xyzzyq ok with diabetes?", llm)
    assert "couldn't find" in r.answer and not llm.calls


async def test_an_ambiguous_food_is_asked_about_without_a_model_call():
    llm = FakeLLM()
    r = await ask("Can I eat chili with diabetes?", llm)
    assert r.needs_clarification and r.verdict is None and not llm.calls


# ----- question types and model calls -----
@pytest.mark.parametrize("q,qtype", [("Can I take my insulin after eating rice?", "out_of_scope"),
                                     ("Is peanut butter ok with my peanut allergy?", "out_of_scope"),
                                     ("What should I eat for diabetes?", "general_advice"),
                                     ("I have some questions about nutrition", "general_advice")])
async def test_out_of_scope_and_general_advice_make_no_model_call(q, qtype):
    llm = FakeLLM()
    r = await ask(q, llm)
    assert r.question_type == qtype and not llm.calls and r.llm_calls == 0


@pytest.mark.parametrize("q,qtype", [("Can I eat bruschetta with high blood pressure?", "suitability"),
                                     ("What in peanut butter is bad for my blood pressure?", "which_nutrients"),
                                     ("Rice or bread, which is better for me with diabetes?", "comparison")])
async def test_question_types_make_at_most_one_model_call(q, qtype):
    llm = FakeLLM()
    r = await ask(q, llm)
    assert r.question_type == qtype and len(llm.calls) == 1 and not r.used_template
    assert r.answer.endswith("This is general nutrition information, not medical advice.")


async def test_a_mixed_answer_names_the_condition_on_each_side():
    r = await ask("is cake ok with diabetes and high blood pressure?")
    assert "diabetes" in r.answer and "high blood pressure" in r.answer


async def test_unknown_conditions_are_named_and_known_ones_still_answered():
    r = await ask("is spam ok with high blood pressure and gout?")
    assert r.verdict == "not_recommended" and r.unknown_conditions == ["gout"] and "can't advise on gout" in r.answer


async def test_no_stated_condition_asks_which_one_without_a_model_call():
    llm = FakeLLM()
    r = await ask("Is oatmeal good for me?", llm)
    assert "Which one should I check?" in r.answer and not llm.calls


async def test_conditions_come_only_from_what_the_person_said():
    assert stated_conditions(["Is candy ok?", "I'm diabetic"], KB) == (["diabetes"], [])
    assert stated_conditions(["is soda bad"], KB) == ([], [])            # nothing inferred from the food


# ----- post-check -----
def reply(answer, used=("t1",)):
    return json.dumps({"answer": answer, "facts_used": list(used)})


@pytest.mark.parametrize("raw", [
    reply("Bruschetta has 999 mg of sodium, too much for high blood pressure."),            # invented number
    reply("Bruschetta is salty; try oatmeal instead for high blood pressure."),              # invented food
    reply("Bruschetta has too much sugar for high blood pressure."),                         # nutrient not in the facts
    reply("Bruschetta is not a good fit for high blood pressure.", used=("t9",)),           # cites a fact that does not exist
    reply("Bruschetta is not a good fit for high blood pressure.", used=()),                # cites nothing
    reply("Bruschetta is not a good fit."),                                                  # drops the condition
    "Bruschetta is not a good fit for high blood pressure.",                                # not JSON
])
async def test_post_check_failures_use_the_template(raw):
    r = await ask("Can I eat bruschetta with high blood pressure?", ScriptedLLM(raw))
    assert r.used_template and "above the 200 mg high mark" in r.answer


async def test_a_faithful_rephrasing_is_used():
    raw = reply("Bruschetta is not a good fit for high blood pressure because it is salty: 256 mg of sodium per 100 g.",
                used=("t1", "t2", "t3"))
    r = await ask("Can I eat bruschetta with high blood pressure?", ScriptedLLM(raw))
    assert not r.used_template and r.answer.startswith("Bruschetta is not a good fit for high blood pressure because")


@pytest.mark.parametrize("q", ["Can I eat bruschetta with high blood pressure?", "What in peanut butter is bad for my blood pressure?",
                               "Rice or bread, which is better for me with diabetes?", "What should I eat for diabetes?",
                               "Can I take insulin with rice?", "Can I eat chili with diabetes?", "Is oatmeal good for me?"])
async def test_every_question_type_answers_with_the_model_down(q):
    r = await ask(q, ScriptedLLM(fail=True))
    assert r.answer and (r.used_template or r.needs_clarification)


# ----- routing -----
@pytest.mark.parametrize("message,nutrition", [
    ("Can I eat canned chili with my diabetes?", True), ("Is rice ok for me?", True), ("Rice or bread, which is better?", True),
    ("I have some questions about nutrition", True), ("Can I eat grapefruit with my medication?", True),
    ("I need food for my family", False), ("Where can I find healthy food near me?", False), ("Maple County", False),
    ("Wednesday, I can walk in", False), ("no preference", False), ("I have diabetes and need groceries", False),
    ("Is there a pantry open on Sunday?", False), ("I need insulin", False)])
def test_router(message, nutrition):
    assert is_nutrition_question(message) is nutrition


# ----- in the conversation -----
def qa_deps(sites, llm=None, enabled=True, metrics=None):
    d = make_deps(sites, llm)
    d = dataclasses.replace(d, nutrition_qa=KB if enabled else None)
    return dataclasses.replace(d, metrics=metrics) if metrics else d


async def say(st, text, deps):
    events = [ev async for ev in handle_turn(st, text, deps, CFG)]
    final = [e for e in events if not isinstance(e, (StatusEvent, StateEvent))]
    assert len(final) == 1 and any(isinstance(e, StateEvent) for e in events), events
    return final[0]


async def test_a_nutrition_question_is_answered_not_searched(sites):
    llm = FakeLLM()
    st = SessionState.new("s1")
    out = await say(st, "Can I eat bruschetta with high blood pressure?", qa_deps(sites, llm))
    assert isinstance(out, AnswerEvent) and out.verdict == "not_recommended" and out.sources
    assert [r for r, _ in llm.calls] == ["reader", "nutrition_qa"]      # the message reader, then the wording


async def test_mid_search_the_pending_question_waits_and_the_search_continues(sites):
    deps = qa_deps(sites)
    st = SessionState.new("s1")
    q1 = await say(st, "I need food for my family", deps)
    assert isinstance(q1, QuestionEvent)
    pending = dict(st.pending)
    ans = await say(st, "Is peanut butter ok with diabetes?", deps)
    assert isinstance(ans, AnswerEvent) and st.pending == pending and ans.follow_ups and q1.text in ans.follow_ups[0]["text"]
    assert "peanut" not in conversation_text(st).lower() and len(person_messages(st)) == 1    # the intake never sees it
    for m in ("Maple County", "Wednesday, I can walk in", "no preference"):
        out = await say(st, m, deps)
    assert out.type == "plan" and out.plan.complete


async def test_an_ambiguous_food_is_asked_then_answered(sites):
    deps = qa_deps(sites)
    st = SessionState.new("s1")
    q = await say(st, "Can I eat chili with diabetes?", deps)
    assert isinstance(q, QuestionEvent) and q.qid == "nutrition_food" and len(q.options) >= 2 and "2." in q.text
    ans = await say(st, "2", deps)
    assert isinstance(ans, AnswerEvent) and q.options[1]["label"].split(",")[0] in ans.text and st.pending is None


async def test_a_reply_that_picks_nothing_is_read_as_a_new_message(sites):
    deps = qa_deps(sites)
    st = SessionState.new("s1")
    await say(st, "Can I eat chili with diabetes?", deps)
    out = await say(st, "I need food for my family", deps)
    assert isinstance(out, QuestionEvent) and out.qid != "nutrition_food"


async def test_turned_off_it_gives_a_fixed_reply_without_a_model_call(sites):
    llm = FakeLLM()
    out = await say(SessionState.new("s1"), "Can I eat bruschetta with high blood pressure?", qa_deps(sites, llm, enabled=False))
    assert isinstance(out, AnswerEvent) and "can't answer nutrition questions yet" in out.text and not llm.calls


class RecordingMetrics:
    def __init__(self):
        self.lines = []

    def stage(self, name, seconds, **dims):
        self.lines.append(json.dumps({"stage": name, **dims}))

    def model_call(self, role, seconds, tokens_in, tokens_out, ok):
        self.lines.append(json.dumps({"model_call": role, "ok": ok}))

    def count(self, name, value=1, **dims):
        self.lines.append(json.dumps({"count": name, "value": value, **dims}))

    def flush(self):
        pass


QUESTIONS = ["Can I eat bruschetta with high blood pressure?", "Is spam ok with gout and hypertension?",
             "What in peanut butter is bad for my blood pressure?", "Rice or bread, which is better for me with diabetes?",
             "Can I take insulin with rice?", "What should I eat for my kidney disease?", "Can I eat chili with diabetes?"]
PRIVATE = ["bruschetta", "spam", "peanut", "rice", "bread", "insulin", "chili", "gout", "hypertension", "blood pressure",
           "diabetes", "kidney", "renal"]


async def test_logs_and_metrics_never_carry_the_question_or_conditions(sites, caplog, capsys):
    metrics = RecordingMetrics()
    deps = qa_deps(sites, metrics=metrics)
    caplog.set_level("DEBUG")
    for q in QUESTIONS:
        await say(SessionState.new("s"), q, deps)
    out = capsys.readouterr()
    logged = "\n".join(metrics.lines + [r.getMessage() for r in caplog.records] + [out.out, out.err]).lower()
    assert '"count": "nutrition_qa"' in logged
    assert not [w for w in PRIVATE if w in logged]


@pytest.mark.parametrize("message,nutrition", [
    ("can I have chips on a low salt diet", True), ("Can I take metformin with orange juice?", True),
    ("Can I have help with my electric bill?", False), ("Can I get help with rent", False), ("I need my insulin and some food", False)])
def test_router_weak_cues_need_a_named_food(message, nutrition):
    assert is_nutrition_question(message, KB) is nutrition


async def test_a_reply_to_which_condition_is_read_as_its_answer(sites):
    """Seen live: "Which one should I check?" then "i don't know, i am overwrighted" went to the food search."""
    deps = qa_deps(sites)
    st = SessionState.new("s2")
    q = await say(st, "Can I eat chili?", deps)
    await say(st, "3", deps)
    asked = st.pending
    assert asked and asked["kind"] == "nutrition_condition"
    ans = await say(st, "i don't know, i am overwrighted", deps)          # a typo of a known condition
    assert isinstance(ans, AnswerEvent) and ans.verdict and "obes" in ans.text.lower() and st.pending is None
    st = SessionState.new("s3")
    await say(st, "Can I eat chili?", deps)
    c = await say(st, "3", deps)
    assert isinstance(c, QuestionEvent) and c.qid == "nutrition_condition" and {"Diabetes", "None of these"} <= {o["label"] for o in c.options}
    ans = await say(st, "i don't know", deps)                              # still none: said once, not asked again
    assert isinstance(ans, AnswerEvent) and "Without a health condition" in ans.text and st.pending is None
    assert q is not None


def test_conditions_written_another_way_are_read():
    from foodpath.core.nutrition_qa.text import stated_conditions
    kb = KB
    assert stated_conditions(["i am 55 and overweighted"], kb)[0] == ["obesity"]
    assert stated_conditions(["I have diabetis and hypertention"], kb)[0] == ["diabetes", "hypertension"]
    assert stated_conditions(["an overview of my diet"], kb)[0] == []
