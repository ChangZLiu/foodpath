"""The day the person picked in the app's calendar: a calendar date, not just a weekday.

The engine's schedule field is a weekday ("tue"), and the search places monthly and one-off schedules on the next such
weekday from today. A date picked weeks ahead ("Tuesday, December 8, 2026") would then be checked against the wrong
Tuesday: a pantry open only on the second Tuesday of the month could be offered on the first. The picked date is read
by code (like a tapped answer, never by the model) and every search of the turn that asks for its weekday is placed on
that date (DatedSites). Past dates are refused."""
from __future__ import annotations

import datetime as dt

from foodpath.core.travel import TZ

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PAST_DATE = "Past dates are not supported. Please pick today or a later date."
BAD_DATE = "That date could not be read. Please pick it again."


def today() -> dt.date:
    return dt.datetime.now(TZ).date()


def read(value: str, now: dt.date | None = None) -> tuple[dt.date | None, str | None]:
    """(the date, None), or (None, the message to show) for a date that cannot be read or has passed."""
    try:
        d = dt.date.fromisoformat(str(value).strip())
    except ValueError:
        return None, BAD_DATE
    if d < (now or today()):
        return None, PAST_DATE
    return d, None


def weekday(d: dt.date | str) -> str:
    return WEEKDAYS[(dt.date.fromisoformat(d) if isinstance(d, str) else d).weekday()]


class DatedSites:
    """A site repository whose searches for the picked date's weekday are placed on that date. A search for another
    weekday (the person typed a different day since) or for no day is passed through unchanged."""

    def __init__(self, sites, day: dt.date):
        self._sites, self.day = sites, day

    def __getattr__(self, name):
        return getattr(self._sites, name)

    def search(self, program, limit: int = 10, near=None, today: dt.date | None = None, now: dt.datetime | None = None):
        asked = str((program.schedule or {}).get("day", "")).strip().lower()[:3]
        if today is None and now is None and asked == weekday(self.day):
            # the real time still drops today's windows that are over, when the picked date is today
            return self._sites.search(program, limit=limit, near=near, today=self.day, now=dt.datetime.now(TZ))
        return self._sites.search(program, limit=limit, near=near, today=today, now=now)
