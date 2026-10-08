"""
Timezone and business hours calculation utilities for Chicago BiFold Access Hub.
Provides robust US Central Time (America/Chicago) calculations with full DST transitions,
requiring zero external third-party dependencies (works offline and without tzdata package).
"""
from __future__ import annotations

import datetime
from typing import List, Optional, Tuple


class ChicagoTimeZone(datetime.tzinfo):
    """
    US Central Timezone (Chicago) with precise Daylight Saving Time rules.
    - Standard Time: UTC-6 (CST)
    - Daylight Time: UTC-5 (CDT)
    - DST starts on the 2nd Sunday in March at 2:00 AM local (UTC 08:00)
    - DST ends on the 1st Sunday in November at 2:00 AM local (UTC 07:00)
    """

    def utcoffset(self, dt: Optional[datetime.datetime]) -> datetime.timedelta:
        return datetime.timedelta(hours=-5 if self._is_dst(dt) else -6)

    def dst(self, dt: Optional[datetime.datetime]) -> datetime.timedelta:
        return datetime.timedelta(hours=1) if self._is_dst(dt) else datetime.timedelta(0)

    def tzname(self, dt: Optional[datetime.datetime]) -> str:
        return "CDT" if self._is_dst(dt) else "CST"

    def _is_dst(self, dt: Optional[datetime.datetime]) -> bool:
        if dt is None:
            return False
        year = dt.year

        # 2nd Sunday in March
        d_mar = datetime.date(year, 3, 1)
        first_sun_mar = 1 + ((6 - d_mar.weekday()) % 7)
        second_sun_mar = first_sun_mar + 7
        dst_start = datetime.datetime(year, 3, second_sun_mar, 2, 0)

        # 1st Sunday in November
        d_nov = datetime.date(year, 11, 1)
        first_sun_nov = 1 + ((6 - d_nov.weekday()) % 7)
        dst_end = datetime.datetime(year, 11, first_sun_nov, 2, 0)

        # Compare naive datetimes
        dt_naive = dt.replace(tzinfo=None)
        return dst_start <= dt_naive < dst_end


CHICAGO_TZ = ChicagoTimeZone()


def get_chicago_now(dt: Optional[datetime.datetime] = None) -> datetime.datetime:
    """Return the current datetime converted to US Central time."""
    if dt is None:
        dt = datetime.datetime.now(datetime.timezone.utc)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(CHICAGO_TZ)


def chicago_to_utc(naive_local: datetime.datetime) -> datetime.datetime:
    """Interpret a naive datetime as Chicago wall-clock time; return it as aware UTC."""
    return naive_local.replace(tzinfo=CHICAGO_TZ).astimezone(datetime.timezone.utc)


def is_within_business_window(
    dt: Optional[datetime.datetime] = None,
    start_hour: int = 8,
    end_hour: int = 17,
    allowed_days: Optional[list[int]] = None,
) -> bool:
    """
    Check if the given datetime falls within the business hours window in Chicago.
    allowed_days: list of weekday integers (0=Monday, 6=Sunday). Default [0, 1, 2, 3, 4] (Mon-Fri).
    start_hour: inclusive starting hour (e.g. 8 for 8:00 AM).
    end_hour: exclusive ending hour (e.g. 17 for 5:00 PM).
    """
    if allowed_days is None:
        allowed_days = [0, 1, 2, 3, 4]  # Monday to Friday

    chi_dt = get_chicago_now(dt)

    if chi_dt.weekday() not in allowed_days:
        return False

    return start_hour <= chi_dt.hour < end_hour
