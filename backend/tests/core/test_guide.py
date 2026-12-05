"""Pantry guide: reference-data integrity and the rules that decide what to take."""
from __future__ import annotations

import re

import pytest

from foodpath.adapters.nutrition_files import load
from foodpath.core.engine.guide import GuideInputs, build_guide, food_tags
from foodpath.core.models import Site

T = load()
PANTRY = Site("p1", "Maple Street Community Pantry", ("Food Assistance",))
MEAL = Site("m1", "Riverton Evening Kitchen", ("Food Assistance",))


def guide(**kw):
    return build_guide(PANTRY, GuideInputs(**kw), T)


def section(g, name):
    return {e["category"]: e for e in g[name]}


def test_reference_data_is_consistent():
    tags = {f"{d}_{n}" for n in T.thresholds for d in ("low", "high")} - T.unusable
    attrs = {a for c in T.categories for a in c.get("attrs", [])}
    for c in T.categories:
        assert c["foods"], f"{c['id']} matches no FNDDS food"
        for ex in c.get("examples", []):
            assert any(re.search(ex["match"], d, re.I) for d, _ in c["foods"]), f"{c['id']}: example {ex['name']} matches nothing"
    for rule in list(T.conditions.values()) + list(T.diets.values()):
        assert set(rule.get("prefer", [])) | set(rule.get("limit", [])) <= tags
        assert set(rule.get("exclude_attrs", [])) <= attrs | {"meat", "animal"}
        assert set(rule.get("go_easy_categories", {})) <= {c["id"] for c in T.categories}
    for f in T.flags.values():
        assert set(f.get("skip_attrs", [])) | set(f.get("adjust_attrs", {})) <= attrs
    assert {"low_potassium", "low_vitamin_d"} <= T.unusable          # "low" with a 0 threshold just means "none"


def test_tags_follow_the_ngqa_thresholds():
    tags = food_tags({"sodium": 120, "sugar": 22.6, "calorie": 300}, T.thresholds, T.unusable)
    assert {"low_sodium", "high_sugar", "high_calorie"} <= tags and "high_sodium" not in tags and "low_sugar" not in tags


def test_no_health_information_gives_staples_and_goes_easy_on_sweets():
    g = guide()
    assert g["title"] == "Groceries for several days" and not g["assumptions"] and not g["skip"]
    take = section(g, "take")
    assert {"canned_beans", "peanut_butter", "rice_grains"} <= set(take)
    assert take["canned_beans"]["examples"][:2] == ["Black beans", "Kidney beans"]
    assert set(section(g, "go_easy")) == {"snacks_sweets", "sweet_drinks"}
    assert "not medical advice" in g["note"] and g["basis"]["sources"]


def test_high_blood_pressure_picks_low_sodium_versions():
    g = guide(conditions=["high blood pressure"])
    assert g["title"] == "Groceries for low-salt meals" and g["basis"]["conditions"] == ["High blood pressure"]
    beans = {**section(g, "take"), **section(g, "pick")}["canned_beans"]
    assert beans["examples"] and all("sodium" in e for e in beans["examples"])      # named with the low-salt version
    assert any("low sodium" in e["why"] for e in g["pick"])                           # categories without enough good versions
    assert "Rinse canned beans" in " ".join(g["tips"])
    staples = {**section(g, "take"), **section(g, "pick")}
    assert {"rice_grains", "eggs", "dry_beans"} <= set(staples)                        # salt comes from the cook, not the food
    assert "Cook it without adding salt." in staples["rice_grains"]["notes"]
    assert "bread" not in section(g, "take")                                           # bread itself is salty
    assert {"snacks_sweets", "sweet_drinks"} <= set(section(g, "go_easy"))


def test_diabetes_goes_easy_on_juice_and_dried_fruit():
    g = guide(conditions=["type 2 diabetes"])
    easy = section(g, "go_easy")
    assert {"juice", "dried_fruit", "sweet_drinks"} <= set(easy) and "blood sugar" in easy["juice"]["why"]
    assert "fresh_fruit" in section(g, "take")


def test_homeless_assumes_no_kitchen_or_fridge_and_says_so():
    g = guide(eligibility=["homeless"])
    skip = section(g, "skip")
    assert {"rice_grains", "pasta", "dry_beans", "oatmeal"} <= set(skip) and skip["rice_grains"]["why"] == "needs cooking"
    assert {"milk", "fresh_meat", "eggs"} <= set(skip) and skip["milk"]["why"] == "needs a fridge"
    assert g["title"] == "No-cook groceries" and "assumed" in g["assumptions"][0]
    assert any("pull-tab" in n for e in g["take"] for n in e["notes"])                 # no can opener
    assert set(g["basis"]["assumed"]) == {"No place to cook", "No fridge", "No can opener", "Little space to store or carry"}


def test_stated_limits_are_not_assumptions():
    g = guide(living=["no_kitchen"])
    assert "rice_grains" in section(g, "skip") and "milk" not in section(g, "skip") and not g["assumptions"]


def test_kidney_disease_defers_to_the_care_team_and_does_not_restrict_protein():
    g = guide(conditions=["chronic kidney disease"])
    assert any("kidney doctor" in tip for tip in g["tips"])
    advice = [e["why"].split("versions that are")[-1] for e in g["pick"]] + [e["why"] for e in g["go_easy"]]
    assert all("protein" not in a for a in advice)                                    # GLEN's ckd -> low_protein is not applied


def test_nut_allergy_skips_nuts_and_warns_about_labels():
    g = guide(conditions=["peanut allergy"])
    skip = section(g, "skip")
    assert {"peanut_butter", "nuts_seeds"} <= set(skip) and any("label" in tip for tip in g["tips"])


def test_vegetarian_drops_meat_and_unknown_text_is_reported():
    g = guide(dietary=["vegetarian"], conditions=["something rare"])
    cats = {e["category"] for k in ("take", "pick", "go_easy", "skip") for e in g[k]}
    assert not cats & {"fresh_meat", "canned_fish_chicken"} and "eggs" in cats
    assert g["basis"]["not_used"] == ["something rare"]


def test_hot_meal_sites_get_meal_advice_and_other_places_get_none():
    g = build_guide(MEAL, GuideInputs(conditions=["diabetes"]), T)
    assert g["kind"] == "meal" and g["title"] == "Low-sugar hot meal" and g["avoid"] == "Sweet drinks, desserts, white bread"
    assert not any("syrup" in tip for tip in g["tips"])                                 # pantry tips stay off meal sites
    assert build_guide(Site("h1", "Shelter", ("Housing and Shelter",)), GuideInputs(), T) is None
    assert build_guide(None, GuideInputs(), T) is None


@pytest.mark.parametrize("name", ["Westside Food Pantry", "County Food Bank", "Community Market"])
def test_pantries_are_recognised(name):
    assert build_guide(Site("x", name, ("Food Assistance",)), GuideInputs(), T)["kind"] == "pantry"
