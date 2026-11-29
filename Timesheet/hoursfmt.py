"""
How lengths of time are shown.

Durations (hours worked, totals, balances) are decimal hours with two places - 8.27 - because that is what payroll
and the Access tables use. Times of day (clock-in, clock-out) are HH:MM, e.g. 07:08. The choice for durations is the
Access setting `hours_display` in T_Hub_Settings: `decimal` (the default) or `hhmm` (8:16).
"""
from __future__ import annotations

import time

_cache = {"at": -1e9, "v": "decimal"}


def mode() -> str:
    """'decimal' or 'hhmm' - the hours_display setting (read at most every 20 seconds)."""
    now = time.monotonic()
    if now - _cache["at"] > 20:
        value = ""
        try:
            import database
            value = (database.get_setting("hours_display") or "").strip().lower()
        except Exception:  # noqa: BLE001 - no settings table yet: use the default
            pass
        _cache.update(at=now, v="hhmm" if value == "hhmm" else "decimal")
    return _cache["v"]


def hhmm(hours) -> str:
    """Always hours:minutes: 8.75 -> '8:45', 0.55 -> '0:33', -3 -> '-3:00'. Blank for None."""
    if hours is None or hours == "":
        return ""
    v = float(hours)
    m = round(abs(v) * 60)
    return ("-" if v < 0 and m else "") + f"{m // 60}:{m % 60:02d}"


def decimal(hours) -> str:
    """Decimal hours, two places: 8.2667 -> '8.27', 5 -> '5.00'. Blank for None."""
    if hours is None or hours == "":
        return ""
    v = round(float(hours) + 0.0, 2)
    return "0.00" if v == 0 else f"{v:.2f}"


def hours_text(hours, as_mode: str | None = None) -> str:
    """A duration the way the Hub is set to show it (decimal unless hours_display says hhmm)."""
    return hhmm(hours) if (as_mode or mode()) == "hhmm" else decimal(hours)
