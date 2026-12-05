"""A fixed "now" for FoodPath in the evaluation (`--today`), without changing the engine.

The model cannot know the date: FoodPath puts a line with the current date at the top of every reading prompt
(core/turn.date_note), and reads the computer's clock there, in core/visit.today() (past dates), in the site search
(adapters/sites_memory: monthly and one-off schedules are placed on the next such weekday from today) and in
core/travel.departure. Typed cases say "tomorrow" or "this Saturday", which must mean the same date on every run.

`freeze(when)` replaces the `datetime` module those four engine modules use with one whose `datetime.now()` returns
`when` (Indiana time). Only those modules: the evaluation's own timing, network calls and logs keep the real clock.
FoodPath runs in-process, so this reaches it; the deployed app (FoodPathLive) cannot be frozen this way.
`check(when)` confirms the engine reads the frozen time; systems.FoodPath calls it before every case."""
from __future__ import annotations

import datetime as _dt
import importlib
import types

MODULES = ("foodpath.core.turn", "foodpath.core.visit", "foodpath.core.travel", "foodpath.adapters.sites_memory")
_frozen: _dt.datetime | None = None


def parse(value: str) -> _dt.datetime:
    """'2026-12-06' (9:00 AM) or '2026-12-06T09:00', Indiana time."""
    from foodpath.core.travel import TZ
    v = _dt.datetime.fromisoformat(value if "T" in value else value + "T09:00")
    return v.replace(tzinfo=TZ) if v.tzinfo is None else v.astimezone(TZ)


class _FrozenDateTime(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return _frozen.astimezone(tz) if tz is not None else _frozen.replace(tzinfo=None)

    @classmethod
    def today(cls):
        return _frozen.replace(tzinfo=None)


class _FrozenDate(_dt.date):
    @classmethod
    def today(cls):
        return _frozen.date()


def freeze(when: _dt.datetime) -> None:
    global _frozen
    _frozen = when
    shim = types.ModuleType("datetime")
    shim.__dict__.update({k: getattr(_dt, k) for k in dir(_dt) if not k.startswith("__")})
    shim.datetime, shim.date = _FrozenDateTime, _FrozenDate
    for name in MODULES:
        m = importlib.import_module(name)
        if getattr(m, "dt", None) is None:
            raise RuntimeError(f"{name} no longer imports datetime as dt: update evaluation/clock.py")
        m.dt = shim
    check(when)


def expected_line(when: _dt.datetime) -> str:
    return when.strftime("%A, %B %-d, %Y")


def check(when: _dt.datetime) -> None:
    """The engine's date line and its today() must show the frozen date; anything else stops the run."""
    from foodpath.core import turn, visit
    line = turn.date_note()
    if expected_line(when) not in line or visit.today() != when.date():
        raise RuntimeError(f"the engine's clock is not frozen at {when.isoformat()}: {line!r}, today {visit.today()}")
