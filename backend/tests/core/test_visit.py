"""The day picked in the app's calendar (core/visit.py): read by code, placed on its date, past dates refused."""
import datetime as dt

from foodpath.adapters.sites_memory import MemorySites
from foodpath.core import visit as VD
from foodpath.core.config import EngineConfig
from foodpath.core.models import ErrorEvent, PlanEvent, SearchProgram, SessionState, Site, StateEvent, StatusEvent
from foodpath.core.turn import handle_turn

FOOD = ("Food Assistance",)


def _next(weekday: int, nth: int, after: dt.date) -> dt.date:
    """The nth such weekday (1-5) of the first month after `after` that has one at least 8 days ahead."""
    month = dt.date(after.year, after.month, 1)
    while True:
        d = month + dt.timedelta(days=(weekday - month.weekday()) % 7 + 7 * (nth - 1))
        if d.month == month.month and d >= after + dt.timedelta(days=8):
            return d
        month = (month + dt.timedelta(days=32)).replace(day=1)


def test_read_refuses_past_dates_and_junk():
    today = dt.date(2026, 12, 1)
    assert VD.read("2026-12-08", today) == (dt.date(2026, 12, 8), None)
    assert VD.read("2026-12-01", today) == (dt.date(2026, 12, 1), None)          # today is fine
    assert VD.read("2026-11-30", today) == (None, VD.PAST_DATE)
    assert VD.read("2027-02-30", today) == (None, VD.BAD_DATE)
    assert VD.weekday("2026-12-08") == "tue"


def test_a_monthly_schedule_is_checked_on_the_picked_date_not_the_next_weekday():
    today = VD.today()
    second_tue = _next(1, 2, today)                     # a 2nd Tuesday at least 8 days ahead
    first_tue = second_tue - dt.timedelta(days=7)
    sites = MemorySites([Site(site_id="m", name="M", categories=FOOD, monthly=(("tue", 600, 720, (2,), ()),))], "t")
    program = SearchProgram(FOOD, schedule={"day": "tue"})
    assert [s.site_id for s in VD.DatedSites(sites, second_tue).search(program)] == ["m"]
    assert VD.DatedSites(sites, first_tue).search(program) == []        # same month, 1st Tuesday: closed
    # another weekday asked (typed since the pick): passed through, the picked date does not apply
    weekly = MemorySites([Site(site_id="w", name="W", categories=FOOD, windows=(("fri", 600, 720),))], "t")
    assert [s.site_id for s in VD.DatedSites(weekly, second_tue).search(SearchProgram(FOOD, schedule={"day": "fri"}))] == ["w"]


async def _final(state, text, deps, **kw):
    events = [ev async for ev in handle_turn(state, text, deps, EngineConfig(), **kw)]
    final = [e for e in events if not isinstance(e, (StatusEvent, StateEvent))]
    assert len(final) == 1, events
    return events, final[0]


async def test_a_past_date_is_an_error_and_the_state_is_not_offered_for_saving(deps):
    st = SessionState.new("s1")
    yesterday = (VD.today() - dt.timedelta(days=1)).isoformat()
    events, final = await _final(st, "I need food", deps, visit_date=yesterday)
    assert isinstance(final, ErrorEvent) and final.code == "past_date" and final.message == VD.PAST_DATE
    assert not any(isinstance(e, StateEvent) for e in events) and st.visit_date is None


async def test_the_picked_date_sets_the_day_of_the_search(deps):
    st = SessionState.new("s1")
    wed = _next(2, 2, VD.today())
    await _final(st, "I need food for my family", deps, visit_date=wed.isoformat())
    assert st.visit_date == wed.isoformat()
    for m in ("Maple County", "I can walk in", "no preference", "no preference"):
        _, final = await _final(st, m, deps)
        if isinstance(final, PlanEvent):
            break
    assert isinstance(final, PlanEvent), final
    assert final.plan.items[0].program["schedule"].get("day") == "wed"
    assert final.plan.visit_date == wed.isoformat()             # the plan is for that date, not the next Wednesday
    from foodpath.app.api import target_date
    assert target_date(final.plan.to_dict(), dt.datetime.now(VD.TZ)) == wed.isoformat()   # what a saved plan is for


async def test_a_picked_date_that_has_passed_is_dropped(deps):
    st = SessionState.new("s1")
    st.visit_date = (VD.today() - dt.timedelta(days=2)).isoformat()
    await _final(st, "I need food for my family", deps)
    assert st.visit_date is None
