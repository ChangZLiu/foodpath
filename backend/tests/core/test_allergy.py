"""Food allergies (core/allergy): ingredients from USDA FNDDS standard recipes and NGQA (ingestion/allergens.py) checked
against the allergies saved on the account; alerts lead the plan's pick list and the nutrition answers."""
from __future__ import annotations

import json

from foodpath.core import allergy as AL
from foodpath.core.nutrition_qa.link import link_food
from foodpath.core.nutrition_qa.picks import pick_list
from foodpath.ingestion.allergens import allergens_in
from tests.core.test_nutrition_qa import KB, ScriptedLLM, ask

PEANUTS = AL.Allergies(("peanuts",))


def test_ingredient_names_map_to_allergens_without_look_alikes():
    cases = {
        "Peanut butter, smooth style, with salt": {"peanuts"},
        "Mixed nuts, with peanuts, salted": {"peanuts", "tree_nuts"},
        "Mixed nuts, without peanuts, unsalted": {"tree_nuts"},
        "Soy sauce made from soy and wheat (shoyu)": {"soy", "wheat", "gluten"},
        "Milk, whole, 3.25% milkfat": {"milk"},
        "Crustaceans, shrimp, mixed species, canned": {"shellfish"},
        "Fish, tuna, light, canned in water": {"fish"},
        "Seeds, sesame butter, tahini": {"sesame"},
        "Barley, pearled, raw": {"gluten"},
        # look-alikes that are not the allergen
        "Eggplant, raw": set(), "Nutmeg, ground": set(), "Coconut milk, canned": set(), "Butternut squash, raw": set(),
        "Oil, soybean, salad or cooking": set(), "Water chestnuts, canned": set(), "Rice flour, white": set(),
    }
    for name, want in cases.items():
        assert allergens_in(name) == want, name


def test_a_food_is_checked_against_the_saved_allergies_with_its_evidence():
    pb = link_food("peanut butter", KB).resolved
    hit = AL.check(pb, PEANUTS)
    assert hit and hit.known and hit.found[0][0] == "peanuts"
    text = AL.alert("peanut butter", hit)
    assert text.startswith("Allergy alert: Peanut butter usually contains peanuts (its USDA standard recipe lists peanut butter")
    assert "Check the package label" in text
    assert not AL.check(link_food("apple", KB).resolved, PEANUTS)               # known, nothing found
    assert AL.check("00000000", PEANUTS).known is False                          # no ingredient list: not "safe"
    # the person's own words are matched against the ingredient names (plural or not)
    yogurt = link_food("yogurt", KB).resolved
    assert AL.check(yogurt, AL.Allergies((), ("yogurt",)))
    assert AL.Allergies.from_health({"allergies": ["soy", "bogus", "milk"], "allergies_other": [" strawberries ", ""]}) \
        == AL.Allergies(("milk", "soy"), ("strawberries",))


async def test_the_plan_pick_list_puts_allergy_foods_first():
    plan = await pick_list(["Rice", "Peanut butter", "Bread"], [], KB, allergies=PEANUTS)
    first = plan["items"][0]
    assert first["food"] == "Peanut butter" and first["group"] == "allergy" and first["allergens"] == ["peanuts"]
    assert first["reason"].startswith("Allergy alert:")
    assert {i["food"]: i["group"] for i in plan["items"][1:]} == {"Rice": "take", "Bread": "take"}
    plan = await pick_list(["Peanut butter"], [], KB)                             # no allergies saved: unchanged
    assert plan["items"][0]["group"] == "take"


async def test_a_food_answer_leads_with_the_alert_with_or_without_a_condition():
    r = await ask("Can I eat peanut butter?", ScriptedLLM("not json"), allergies=PEANUTS)
    assert r.answer.startswith("Allergy alert: Peanut butter usually contains peanuts") and r.allergy_alerts
    raw = json.dumps({"answer": "Peanut butter is not a good fit for high blood pressure.", "facts_used": ["t1"]})
    r = await ask("Can I eat peanut butter with high blood pressure?", ScriptedLLM(raw), allergies=PEANUTS)
    assert r.answer.startswith("Allergy alert:") and "high blood pressure" in r.answer
    r = await ask("Can I eat an apple with high blood pressure?", ScriptedLLM("not json"), allergies=PEANUTS)
    assert "Allergy alert" not in r.answer and not r.allergy_alerts


def test_a_pick_list_checked_for_allergies_is_kept_private_on_saved_plans():
    from foodpath.app.api import split_health
    guide = {"kind": "pantry", "basis": {}, "picks": {"items": [], "conditions": [], "allergies_checked": True}}
    plan, health = split_health({"items": [{"need_id": "n1", "program": {}, "guide": guide}]})
    assert plan["items"][0]["guide"] == {"kind": "pantry", "private": True} and health["guides"]["n1"] == guide
    plan, health = split_health({"items": [{"need_id": "n1", "program": {}, "guide": {**guide, "picks": {"items": []}}}]})
    assert "private" not in plan["items"][0]["guide"]
