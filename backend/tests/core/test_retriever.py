"""Final site choice: the retriever's pick, validated, preferring sites whose eligibility the person meets."""
from foodpath.core.engine import retriever as RT
from foodpath.core.models import Site

PANTRY = Site("vet", "River County Veterans Pantry", ("Food Assistance",), city="Riverton", eligibility=("veteran",))
KITCHEN = Site("kit", "Riverton Evening Kitchen", ("Food Assistance",), city="Riverton")
SENIORS = Site("sen", "Senior Meals", ("Food Assistance",), city="Riverton", eligibility=("senior",))


def test_a_pick_the_person_may_not_qualify_for_gives_way():
    """Seen live: a family that never mentioned veterans was sent to a veterans-only pantry."""
    program = {"eligibility": []}
    assert RT.choose_sites(["vet"], [[PANTRY, KITCHEN]], [program]) == [KITCHEN]
    assert RT.rank_by_fit([PANTRY, KITCHEN], program) == [KITCHEN, PANTRY]       # shown to the model in this order


def test_a_stated_eligibility_keeps_the_pick():
    assert RT.choose_sites(["vet"], [[PANTRY, KITCHEN]], [{"eligibility": ["veteran"]}]) == [PANTRY]


def test_when_every_match_has_requirements_the_pick_stands():
    assert RT.choose_sites(["vet"], [[SENIORS, PANTRY]], [{"eligibility": "none"}]) == [PANTRY]
    assert RT.choose_sites([], [[SENIORS, PANTRY]], [{}]) == [SENIORS]               # no pick: top result


def test_without_programs_the_old_behaviour_is_kept():
    assert RT.choose_sites(["vet"], [[PANTRY, KITCHEN]]) == [PANTRY]


def test_a_site_that_serves_a_stated_eligibility_is_preferred():
    program = {"eligibility": ["senior"]}
    assert RT.rank_by_fit([KITCHEN, PANTRY, SENIORS], program) == [SENIORS, KITCHEN, PANTRY]
    assert RT.choose_sites(["kit"], [[KITCHEN, SENIORS]], [program]) == [SENIORS]     # the model chose the general site
