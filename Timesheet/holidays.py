"""
Public holidays, for the weekly submit window.

A week is normally submitted from Friday. When Friday is a holiday nobody works, so the window opens on the last working day
before it (Thursday, or earlier if that is a holiday too). The days are the US federal holidays (with the usual "observed"
rule: a Saturday holiday is taken on the Friday, a Sunday one on the Monday), plus any extra company days the owner adds on
the Email page's settings as `company_holidays` (comma-separated YYYY-MM-DD).
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

logger = logging.getLogger("hub.timesheet.holidays")


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def federal_holidays(year: int) -> dict[date, str]:
    """Observed US federal holidays for one year: {date: name}."""
    fixed = [(date(year, 1, 1), "New Year's Day"), (date(year, 6, 19), "Juneteenth"), (date(year, 7, 4), "Independence Day"),
             (date(year, 11, 11), "Veterans Day"), (date(year, 12, 25), "Christmas Day")]
    out = {_observed(d): n for d, n in fixed}
    out[_nth_weekday(year, 1, 0, 3)] = "Martin Luther King Jr. Day"
    out[_nth_weekday(year, 2, 0, 3)] = "Presidents' Day"
    out[_last_weekday(year, 5, 0)] = "Memorial Day"
    out[_nth_weekday(year, 9, 0, 1)] = "Labor Day"
    out[_nth_weekday(year, 10, 0, 2)] = "Columbus Day"
    out[_nth_weekday(year, 11, 3, 4)] = "Thanksgiving"
    return out


def _company_days() -> set[date]:
    try:
        from mailer import email_store
        raw = email_store.get_setting("company_holidays") or ""
    except Exception:  # noqa: BLE001 - no settings store (tests, tooling): federal days only
        return set()
    days = set()
    for part in str(raw).replace(";", ",").split(","):
        part = part.strip()
        if part:
            try:
                days.add(date.fromisoformat(part))
            except ValueError:
                logger.warning("company_holidays: '%s' is not a date (YYYY-MM-DD)", part)
    return days


def is_holiday(day: date) -> bool:
    return day in federal_holidays(day.year) or day in _company_days() or (
        day.month == 12 and day.day == 31 and day in federal_holidays(day.year + 1))   # New Year's observed on 31 Dec


def holiday_name(day: date) -> str:
    return federal_holidays(day.year).get(day) or ("Company holiday" if day in _company_days() else "")


def submit_opens(week_start: date) -> date:
    """The day a week (Sunday start) can first be submitted: Friday, or the last working day before it if Friday is a holiday."""
    d = week_start + timedelta(days=5)                      # Friday
    while d > week_start + timedelta(days=1) and (d.weekday() >= 5 or is_holiday(d)):
        d -= timedelta(days=1)
    return d
