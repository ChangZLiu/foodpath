"""Food matching when the word rules are unsure (nutrition_qa/match.py), and questions about several foods at once."""
from __future__ import annotations

import json

from foodpath.core import allergy as AL
from foodpath.core.nutrition_qa import match as MT
from foodpath.core.nutrition_qa import text as X
from tests.core.test_nutrition_qa import KB, ScriptedLLM, ask


def test_the_safety_check_catches_a_match_without_the_food_word():
    for name, ok in (("soda crackers", False), ("hearty soups", False), ("grape jelly", False), ("canned beef ravioli", False),
                     ("peanut butter", True), ("canned tuna", True), ("soda", True), ("pancake mix", True)):
        from foodpath.core.nutrition_qa.link import link_food
        assert MT.trusted(name, link_food(name, KB).resolved, KB) is ok, name
    # the right food is among the options the model chooses from
    assert any("Crackers" in KB.foods[c].desc for c in MT.options("soda crackers", KB))
    assert any(KB.foods[c].desc.startswith("Soup") for c in MT.options("hearty soups", KB))


async def test_the_model_only_picks_a_listed_option_and_without_it_nothing_is_guessed():
    MT._CACHE.clear()
    opts = MT.options("soda crackers", KB)
    crackers = next(i for i, c in enumerate(opts, 1) if KB.foods[c].desc.startswith("Crackers"))
    llm = ScriptedLLM(json.dumps({"choices": {"1": crackers, "2": 99}}))       # 99: not an option
    out, res = await MT.resolve(["soda crackers", "hearty soups", "peanut butter"], KB, llm)
    assert KB.foods[out["soda crackers"]].desc.startswith("Crackers") and out["hearty soups"] is None
    assert KB.foods[out["peanut butter"]].desc == "Peanut butter" and len(llm.calls) == 1   # trusted names: no call
    MT._CACHE.clear()
    out, res = await MT.resolve(["soda crackers"], KB, ScriptedLLM(fail=True))
    assert out == {"soda crackers": None} and res is None                      # no model answer: not checked
    MT._CACHE.clear()


def test_a_list_of_foods_is_split_but_one_food_with_and_stays_whole():
    split = lambda q: X.mentions(q, KB, compare=X.question_kind(q) == "compare")   # noqa: E731
    assert split("Can I eat peanut butter, bread, cereal and apples with diabetes?") == ["peanut butter", "bread", "cereal", "apple"]
    assert split("Can I have eggs, milk, and toast?") == ["egg", "milk", "toast"]
    assert split("Is mac and cheese ok for high blood pressure?") == ["mac cheese"]
    assert split("Is peanut butter and jelly good for diabetes?") == ["peanut butter jelly"]
    assert split("rice or bread with diabetes?") == ["rice", "bread"]


async def test_several_foods_are_answered_one_by_one_with_allergy_alerts():
    MT._CACHE.clear()
    r = await ask("Can I eat peanut butter, bread, soda crackers and apples with diabetes?", ScriptedLLM("not json"),
                  allergies=AL.Allergies(("peanuts",)))
    parts = r.answer.split("\n\n")
    assert parts[0].startswith("Allergy alert: Peanut butter usually contains peanuts") and "diabetes" in parts[0]
    assert parts[1].startswith("Bread") and "diabetes" in parts[1]
    assert "soda cracker" in parts[2] and "didn't check" in parts[2]           # no model to match it: said, not guessed
    assert parts[3].startswith("Apple")
    assert not r.needs_clarification and r.allergy_alerts and len(r.foods) == 3
    MT._CACHE.clear()
