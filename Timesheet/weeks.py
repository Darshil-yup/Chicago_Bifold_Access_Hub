"""
Excel-compatible week arithmetic.

The workbook keyed everything on `WEEKNUM(TODAY(), 1)` — Excel's "weeks start
Sunday, week 1 is the week containing January 1" convention. That is *not* ISO
8601 (which starts Monday and can put Jan 1 in week 52 of the previous year),
so `datetime.isocalendar()` is the wrong tool and would silently shift a third
of the imported rows by a week.

Everything here is pure and defined against `date`, so the reports can be
tested without a database.
"""
from __future__ import annotations

from datetime import date, timedelta

# Python's weekday(): Monday=0 … Sunday=6. Excel's WEEKDAY(…,1): Sunday=1 … Saturday=7.
_PY_SUNDAY = 6


def sunday_on_or_before(d: date) -> date:
    """The Sunday that starts the week containing `d`."""
    # weekday() gives Mon=0..Sun=6; days since Sunday is (weekday + 1) % 7.
    return d - timedelta(days=(d.weekday() + 1) % 7)


def week_one_start(year: int) -> date:
    """Start of Excel week 1 — the Sunday on or before January 1."""
    return sunday_on_or_before(date(year, 1, 1))


def week_start(d: date) -> date:
    """Alias for the Sunday starting `d`'s week. The canonical entry key."""
    return sunday_on_or_before(d)


def week_number(d: date) -> int:
    """
    Excel WEEKNUM(d, 1).

    Late-December dates whose Sunday already belongs to the next year's week 1
    are reported as week 1 — matching Excel, which counts from the Sunday on or
    before Jan 1 of the year the *week* falls in, not the day.
    """
    start = sunday_on_or_before(d)
    # A week starting in late December can still be next year's week 1.
    if start >= week_one_start(d.year + 1):
        return 1
    return ((start - week_one_start(d.year)).days // 7) + 1


def week_year(d: date) -> int:
    """The year whose week numbering `d`'s week belongs to (see `week_number`)."""
    start = sunday_on_or_before(d)
    return d.year + 1 if start >= week_one_start(d.year + 1) else d.year


def start_of_week(year: int, week_no: int) -> date:
    """The Sunday that starts week `week_no` of `year`. Inverse of week_number."""
    return week_one_start(year) + timedelta(days=(week_no - 1) * 7)


def week_days(start: date) -> list[date]:
    """Sunday … Saturday for a week beginning at `start`."""
    return [start + timedelta(days=i) for i in range(7)]


def label(start: date) -> str:
    """'07/05/2026 - 07/11/2026' — the workbook's C5 header, character for character."""
    end = start + timedelta(days=6)
    return f"{start.strftime('%m/%d/%Y')} - {end.strftime('%m/%d/%Y')}"
