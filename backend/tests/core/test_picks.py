"""The plan's pick list: a place's listed foods judged with the NGQA rules (nutrition_qa/picks)."""
from __future__ import annotations

import json

from foodpath.adapters.nutrition_files import load, load_qa
from foodpath.core.models import LLMResult
from foodpath.core.nutrition_qa import picks

KB = load_qa()
TABLES = load()
LITTLE_FLOWER = ["oatmeal (individual packets)", "canned vegetables (15 oz)", "mac n' cheese", "ravioli / SpaghettiOs with meat",
                 "cereal", "soup", "paper and personal products"]


class ScriptedLLM:
    def __init__(self, reply: str = "", fail: bool = False):
        self.reply, self.fail, self.calls = reply, fail, []

    async def complete(self, req):
        self.calls.append(req)
        if self.fail:
            raise ConnectionError("endpoint down")
        return LLMResult(text=self.reply, tokens_in=50, tokens_out=20)


def groups(result) -> dict:
    return {i["food"]: i["group"] for i in result["items"]}


async def test_high_blood_pressure_sorts_the_listed_foods_by_the_rules():
    r = await picks.pick_list(LITTLE_FLOWER, ["hypertension"], KB, TABLES)
    g = groups(r)
    assert g["oatmeal (individual packets)"] == "take"                      # 103 mg sodium: at or below the low mark
    assert g["soup"] == "go_easy" and g["cereal"] == "go_easy"               # above the 200 mg high mark
    assert g["canned vegetables (15 oz)"] == "pick"                          # some versions fit: the low-sodium ones
    assert "paper and personal products" not in g                            # not a food
    oat = next(i for i in r["items"] if i["food"].startswith("oatmeal"))
    assert "103 mg of sodium" in oat["reason"] and "high blood pressure" in oat["reason"]
    assert r["conditions"] == ["high blood pressure"] and [i["group"] for i in r["items"]] == sorted(
        (i["group"] for i in r["items"]), key=picks.GROUPS.index)


async def test_without_conditions_every_food_is_a_plain_pick_and_no_model_is_called():
    llm = ScriptedLLM()
    r = await picks.pick_list(LITTLE_FLOWER, [], KB, TABLES, llm=llm)
    assert set(groups(r).values()) == {"take"} and not llm.calls and all(i["reason"] == "" for i in r["items"])


async def test_no_kitchen_leaves_out_foods_that_need_cooking():
    r = await picks.pick_list(["pasta", "peanut butter"], ["diabetes"], KB, TABLES, no_kitchen=True)
    assert groups(r)["pasta"] == "skip"


async def test_the_model_phrases_the_sentence_only_when_it_passes_the_post_check():
    many = lambda answer, used: json.dumps({"items": [{"id": "1", "answer": answer, "facts_used": used}]})   # noqa: E731
    good = ScriptedLLM(many("Oatmeal is a good choice for high blood pressure. It is low in sodium.", ["t1", "t2", "t3"]))
    r = await picks.pick_list(["oatmeal"], ["hypertension"], KB, TABLES, llm=good)
    assert r["items"][0]["reason"] == "Oatmeal is a good choice for high blood pressure. It is low in sodium." and len(good.calls) == 1
    made_up = ScriptedLLM(many("Oatmeal has only 5 mg of sodium, great for high blood pressure.", ["t1"]))
    r = await picks.pick_list(["oatmeal"], ["hypertension"], KB, TABLES, llm=made_up)
    assert "103 mg of sodium" in r["items"][0]["reason"]                    # an invented number: the template is kept
    r = await picks.pick_list(["oatmeal"], ["hypertension"], KB, TABLES, llm=ScriptedLLM(fail=True))
    assert "103 mg of sodium" in r["items"][0]["reason"]


async def test_every_listed_food_is_worded_in_one_call_and_unsure_names_matched_in_one_more():
    foods = ["oatmeal", "peanut butter", "canned tuna", "rice", "pasta", "bread", "cereal", "soup", "beans", "apple",
             "milk", "eggs", "chicken", "crackers", "soda crackers"]                   # more than the old limit of 12
    calls = []

    class Router:            # the matcher's call, then the wording call
        async def complete(self, req):
            calls.append(req.purpose)
            if req.purpose == "food_match":
                return type("R", (), {"text": json.dumps({"choices": {"1": 2}})})()
            return type("R", (), {"text": "not json"})()
    r = await picks.pick_list(foods, ["hypertension"], KB, TABLES, llm=Router())
    assert calls == ["food_match", "nutrition_qa_many"]
    assert len(r["items"]) == len(foods)
    soda = next(i for i in r["items"] if i["food"] == "soda crackers")
    assert soda["matched"] and "cracker" in soda["matched"].lower()       # not "Soft drink"


def test_account_condition_tags_map_to_the_rules():
    assert picks.condition_ids(["high_blood_pressure", "kidney_disease", "diabetes"], ["obesity"], KB) == [
        "obesity", "hypertension", "renal_diet", "diabetes"]


async def test_a_place_listing_no_food_we_know_gets_no_pick_list():
    assert await picks.pick_list(["hot meal", "groceries", "household essentials (as available)"], [], KB, TABLES) is None


async def test_the_plan_guide_of_a_pantry_that_lists_foods_carries_the_pick_list(sites):
    from foodpath.core.engine import guide as GD
    from foodpath.core.models import PlanItem, SessionState, Site
    from foodpath.core.turn import Run, add_pick_lists
    from foodpath.core.config import EngineConfig
    from tests.conftest import make_deps
    deps = make_deps(sites, llm=ScriptedLLM(fail=True))
    deps.nutrition_qa = KB
    run = Run(SessionState.new("s1", "u1"), deps, EngineConfig(), GD.GuideInputs(conditions=["high_blood_pressure"]))
    pantry = Site("lf", "Little Flower Food Pantry", ("Food Assistance",), foods=tuple(LITTLE_FLOWER))
    meal = Site("dsk", "Downtown Soup Kitchen", ("Food Assistance",), foods=("soup",))
    items = [PlanItem("n1", "food", pantry, {}, guide=GD.build_guide(pantry, run.guide_inputs, deps.nutrition)),
             PlanItem("n2", "food", meal, {}, guide=GD.build_guide(meal, run.guide_inputs, deps.nutrition))]
    await add_pick_lists(run, items)
    assert groups(items[0].guide["picks"])["soup"] == "go_easy" and items[0].guide["kind"] == "pantry"
    assert "picks" not in items[1].guide                                     # a hot meal: nothing to pick
