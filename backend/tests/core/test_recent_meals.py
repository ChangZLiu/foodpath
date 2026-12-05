"""The last two days' meal history in the food advice (core/meals/recent): the phrasing call is told what the person
already ate, and the post-check lets those foods be named; the verdicts stay the rules'."""
from __future__ import annotations

import datetime as dt
import json

from foodpath.core.meals import recent as MR
from foodpath.core.models import MealEntry
from foodpath.core.travel import TZ
from tests.core.test_nutrition_qa import ScriptedLLM, ask

NOW = dt.datetime(2026, 11, 19, 18, 30, tzinfo=TZ)        # Thursday evening


def entry(date, created, *foods, meal="lunch"):
    return MealEntry(entry_id=created, date=date, created_at=created,
                     items=[{"meal": meal, "food": f, "servings": s, "approx": s is None} for f, s in foods])


def test_the_last_two_days_newest_first_with_their_times():
    entries = [entry("2026-11-17", "2026-11-17T17:00:00Z", ("oatmeal", 1)),                        # three days ago: left out
               entry("2026-11-18", "2026-11-18T17:40:00Z", ("Pizza", 2), ("soda", None)),
               entry("2026-11-19", "2026-11-19T13:05:00Z", ("eggs", 1), meal="breakfast")]
    got = MR.eaten(entries, NOW)
    assert [e.food for e in got] == ["eggs", "Pizza", "soda"]
    assert got[0].when == "Thu, Nov 19, breakfast, 1 serving, logged Nov 19 8:05 AM"
    assert got[1].when == "Wed, Nov 18, lunch, 2 servings, logged Nov 18 12:40 PM"
    assert got[2].when == "Wed, Nov 18, lunch, logged Nov 18 12:40 PM"                              # amount unknown
    block = MR.prompt_block(got, NOW)
    assert block.startswith("Now: Thu, Nov 19, 6:30 PM (Indiana time).\n"
                            "Consider that the person already ate the following items:\n- eggs (Thu, Nov 19")
    assert MR.prompt_block([]) == "" and MR.since(NOW) == "2026-11-18"


async def test_the_phrasing_call_is_told_what_they_ate_and_may_name_it():
    eaten = (MR.Eaten("Pizza", "Wed, Nov 18, lunch, 2 servings, logged Nov 18 12:40 PM"),)
    raw = json.dumps({"answer": "You had pizza yesterday, and bruschetta is salty too: not a good fit for high blood pressure.",
                      "facts_used": ["t1", "t2", "t3"]})
    llm = ScriptedLLM(raw)
    r = await ask("Can I eat bruschetta with high blood pressure?", llm, eaten=eaten)
    user = llm.calls[0].messages[1]["content"]
    assert "Consider that the person already ate the following items:\n- Pizza (Wed, Nov 18, lunch, 2 servings" in user
    assert not r.used_template and r.answer.startswith("You had pizza yesterday") and r.verdict == "not_recommended"
    # without the history, naming pizza is an invented food: the template is used
    llm = ScriptedLLM(raw)
    r = await ask("Can I eat bruschetta with high blood pressure?", llm)
    assert r.used_template and "already ate" not in llm.calls[0].messages[1]["content"]


# ----- the amount already eaten, added up by the rules -----
PIZZA = MR.Eaten("Pizza", "Wed, Nov 18, lunch, 2 servings", {"sodium": 1280.0, "sugar": 7.7}, 214.0)     # 598 mg / 100 g
SODA = MR.Eaten("soda", "Wed, Nov 18, lunch", {"sodium": 40.0, "sugar": 32.0}, 355.0)                  # 11 mg / 100 g
NOTE = "You've already had about 1,300 mg of sodium from the meals you logged since yesterday, including Pizza."


async def test_the_rules_add_up_what_they_already_ate_for_the_nutrient_that_counts():
    r = await ask("Can I eat bruschetta with high blood pressure?", ScriptedLLM("not json"), eaten=(PIZZA, SODA))
    assert r.used_template and r.verdict == "not_recommended"          # the verdict is still the food's own
    assert NOTE in r.answer                                             # 1,280 + 40 mg, rounded; only pizza was salty
    # the phrased reply must keep the amount, else the template is used
    for text, kept in [("Bruschetta is salty, so it's not a good fit for high blood pressure.", False),
                       ("You already had about 1,300 mg of sodium, mostly from Pizza. Bruschetta is not a good fit for "
                        "high blood pressure: it is salty too.", True)]:
        llm = ScriptedLLM(json.dumps({"answer": text, "facts_used": ["t1", "h1"]}))
        r = await ask("Can I eat bruschetta with high blood pressure?", llm, eaten=(PIZZA, SODA))
        assert "h1: (user, already ate since yesterday, sodium) [about 1,300 mg of sodium" in llm.calls[0].messages[1]["content"]
        assert r.used_template is not kept and (r.answer.startswith(text) if kept else NOTE in r.answer)


async def test_nothing_is_added_when_nothing_they_ate_was_high_in_it():
    r = await ask("Can I eat bruschetta with high blood pressure?", ScriptedLLM("not json"), eaten=(SODA,))
    assert "already had" not in r.answer
    r = await ask("Can I eat bruschetta with diabetes?", ScriptedLLM("not json"), eaten=(PIZZA,))
    assert "already had" not in r.answer                                # pizza was salty, not sugary


async def test_the_plan_pick_list_says_it_too():
    from foodpath.core.nutrition_qa.picks import pick_list
    from tests.core.test_nutrition_qa import KB
    plan = await pick_list(["Bread", "Bananas"], ["hypertension"], KB, eaten=(PIZZA, SODA))
    reasons = {i["food"]: (i["group"], i["reason"]) for i in plan["items"]}
    assert reasons["Bread"][0] == "go_easy" and reasons["Bread"][1].endswith(NOTE)
    assert "already had" not in reasons["Bananas"][1]
