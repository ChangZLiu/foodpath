"""Groceries or a meal (core/food_kind.py): read from the person's words, else from the cooking answer; it orders
the places found, the other kind kept as options."""
from foodpath.core import food_kind as FK
from foodpath.core.engine import retriever as RT
from foodpath.core.models import Site

FOOD = ("Food Assistance",)


def test_asked_reads_the_latest_message_that_names_one_kind():
    assert FK.asked(["I'm 72 and I don't drive. I need groceries on Tuesday, December 8."]) == "pantry"
    assert FK.asked(["Where can I get a hot meal around lunchtime?"]) == "meal"
    assert FK.asked(["Is there a food pantry open tonight?"]) == "pantry"
    assert FK.asked(["I need food on Tuesday, December 8", "Photo ID, Senior (60+)"]) is None
    assert FK.asked(["I need groceries", "actually, just a hot meal today"]) == "meal"
    assert FK.asked(["Necesito una despensa"]) == "pantry"


def test_wanted_falls_back_on_the_cooking_answer():
    assert FK.wanted(["I need food"], "none") == "meal"
    assert FK.wanted(["I need food"], "cook") == "pantry"
    assert FK.wanted(["I need food"], "heat") == "pantry"
    assert FK.wanted(["I need food"], None) is None
    assert FK.wanted(["I need groceries"], "none") == "pantry"       # what they asked for wins


MEAL = Site(site_id="meal", name="Park Center – Community Meal", categories=FOOD)
SENIOR_MEAL = Site(site_id="smeal", name="Senior Lunch Program", categories=FOOD, eligibility=("senior",))
PANTRY = Site(site_id="pantry", name="St. Mark – Food Pantry", categories=FOOD)
BOXES = Site(site_id="boxes", name="Hope Church", categories=FOOD, food_format="pre-packed box")


def test_the_wanted_kind_comes_first_and_the_other_stays():
    nearest_first = [MEAL, PANTRY, BOXES]
    assert [s.site_id for s in RT.rank_by_kind(nearest_first, {}, "pantry")] == ["pantry", "boxes", "meal"]
    assert [s.site_id for s in RT.rank_by_kind(nearest_first, {}, "meal")] == ["meal", "pantry", "boxes"]
    assert RT.rank_by_kind(nearest_first, {}, None) == nearest_first


def test_a_senior_asking_for_groceries_is_not_swapped_to_senior_meals():
    program = {"eligibility": ["senior"]}
    ranked = RT.rank_by_kind(RT.rank_by_fit([SENIOR_MEAL, PANTRY], program), program, "pantry")
    assert [s.site_id for s in RT.choose_sites([], [ranked], [program], ["pantry"])] == ["pantry"]
    # asking for a meal, the meal that serves seniors is the pick
    ranked = RT.rank_by_kind(RT.rank_by_fit([PANTRY, SENIOR_MEAL], program), program, "meal")
    assert [s.site_id for s in RT.choose_sites([], [ranked], [program], ["meal"])] == ["smeal"]


def test_only_meals_in_reach_still_gives_a_meal():
    assert [s.site_id for s in RT.choose_sites([], [RT.rank_by_kind([MEAL], {}, "pantry")], [{}], ["pantry"])] == ["meal"]


def test_a_place_with_no_evidence_of_its_kind_ranks_between_the_kinds():
    youth = Site(site_id="youth", name="Good News Ministries - Youth Center", categories=FOOD, program="Youth Center")
    listed = Site(site_id="listed", name="Hope House", categories=FOOD, foods=("rice", "canned beans"))
    assert FK.kind_of(youth) is None and FK.kind_of(listed) == "pantry" and FK.kind_of(MEAL) == "meal"
    assert [s.site_id for s in RT.rank_by_kind([MEAL, youth, listed], {}, "pantry")] == ["listed", "youth", "meal"]
    assert [s.site_id for s in RT.rank_by_kind([youth, listed, MEAL], {}, "meal")] == ["meal", "youth", "listed"]


def test_a_site_serves_any_one_of_its_groups():
    from foodpath.adapters.sites_memory import MemorySites
    from foodpath.core.models import SearchProgram
    multi = Site(site_id="multi", name="County Council – Food Pantry", categories=FOOD, eligibility=("disability", "low_income", "senior"))
    vets = Site(site_id="vets", name="Veterans Pantry", categories=FOOD, eligibility=("veteran",))
    s = MemorySites([multi, vets, PANTRY], "t")
    ids = lambda e: sorted(x.site_id for x in s.search(SearchProgram(FOOD, eligibility=e)))   # noqa: E731
    assert ids(("senior",)) == ["multi", "pantry"]              # a senior fits a site for seniors, disability or low income
    assert ids(("family",)) == ["pantry"]
    assert ids(()) == ["multi", "pantry", "vets"]               # nothing said: no filter (ranked by unmet_eligibility)
    assert RT.unmet_eligibility(multi, {"eligibility": ["senior"]}) == set()
    assert RT.unmet_eligibility(vets, {"eligibility": ["senior"]}) == {"veteran"}


def test_the_other_kind_is_named_as_a_substitute():
    assert FK.substitute(MEAL, "pantry") == "meal" and FK.substitute(PANTRY, "meal") == "pantry"
    assert FK.substitute(PANTRY, "pantry") == "" and FK.substitute(MEAL, None) == ""
    unknown = Site(site_id="u", name="Hope Center", categories=FOOD)
    assert FK.substitute(unknown, "pantry") == ""                     # not known to be the other kind: not called one
    from foodpath.core.models import PlanItem
    item = PlanItem("need-1", "Food Assistance", MEAL, {}, FK.SUBSTITUTE_NOTE["meal"], substitute="meal")
    assert PlanItem.from_dict(item.to_dict()).substitute == "meal"
