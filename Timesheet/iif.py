"""
QuickBooks .IIF timesheet export.

A pure writer: it is handed the same `entries` rows the CSV export reads and
returns the text of an IIF file. One TIMEACT line per entry per day that has
hours (the CSV carries a week per row with a Sun..Sat split; QuickBooks wants a
line per day). Tab separated, CRLF endings, no quoting - IIF has no quoting
rules, so tabs and newlines inside a value are turned into spaces instead.

The column set follows the standard QuickBooks timer export. It has not been
verified against the client's QuickBooks: import one file there before relying
on it.
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta
from typing import Iterable, Mapping

from . import weeks

COMPANY = "Chicago BiFold"
DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")

_SEP = re.compile(r"[\t\r\n]+")
_COLON = re.compile(r"\s*:\s*")


def clean(value) -> str:
    """A value safe for a tab-separated IIF cell: tabs and line breaks become one space."""
    if value is None:
        return ""
    return _SEP.sub(" ", str(value)).strip()


def job_key(name) -> str:
    """How a job name is compared: spacing and case ignored, as the Timesheet's own job list does."""
    return " ".join(str(name or "").split()).lower()


def load_job_map(conn) -> dict[str, str]:
    """{job_key(job_name): QuickBooks 'Customer:Job' name} from the jobs table; the first listing of a name wins.

    The Timesheet stores customer_job as "Customer: Job" (a space after the colon); QuickBooks' own name for a
    sub-job has none, so the spacing around the colon is dropped.
    """
    out: dict[str, str] = {}
    for r in conn.execute("SELECT job_name, customer_job FROM jobs ORDER BY active DESC, sq, id"):
        key = job_key(r["job_name"])
        qb = _COLON.sub(":", clean(r["customer_job"]))      # the sheet stores "Customer: Job"; QuickBooks names it "Customer:Job"
        if key and qb and key not in out:
            out[key] = qb
    return out


def duration(hours) -> str:
    """Hours as QuickBooks wants a duration: H:MM, rounded to the nearest minute (7.5 -> 7:30)."""
    minutes = int(round(float(hours) * 60))
    return f"{minutes // 60}:{minutes % 60:02d}"


def _us_date(d: date) -> str:
    return f"{d.month}/{d.day}/{d.year}"


def _hours(v) -> float:
    try:
        return float(v) if v not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


def build_iif(
    entries: Iterable[Mapping],
    jobs: Mapping[str, str] | None = None,
    *,
    today: date | None = None,
    now: int | None = None,
    company: str = COMPANY,
) -> str:
    """
    The text of an IIF file for these timesheet entries.

    `entries` are rows with employee, week_start (YYYY-MM-DD, a Sunday), job,
    service_item, notes and the sun..sat hours. `jobs` maps job_key(job name) to
    the QuickBooks "Customer:Job"; a job not in it is written as the entry holds
    it, which is what the CSV shows. Lines with no hours are left out. Sorted by
    date, then employee, then job.
    """
    jobs = jobs or {}
    today = today or date.today()
    stamp = int(time.time()) if now is None else int(now)

    acts: list[tuple] = []
    for e in entries:
        try:
            start = datetime.strptime(str(e["week_start"])[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError, KeyError):
            continue
        job = clean(jobs.get(job_key(e["job"]), e["job"]))
        emp = clean(e["employee"])
        item = clean(e["service_item"])
        note = clean(e["notes"])
        for offset, col in enumerate(DAYS):
            h = _hours(e[col])
            if h <= 0 or int(round(h * 60)) <= 0:
                continue
            day = start + timedelta(days=offset)
            acts.append((day, emp.casefold(), job.casefold(), day, job, emp, item, duration(h), note))
    acts.sort(key=lambda a: a[:3])

    lines = [
        "!TIMERHDR\tVER\tREL\tCOMPANYNAME\tIMPORTEDBEFORE\tFROMTIMER\tCOMPANYCREATETIME",
        f"TIMERHDR\t8\t0\t{clean(company)}\tN\tN\t{stamp}",
        "!HDR\tPROD\tVER\tREL\tIIFVER\tDATE\tTIME\tACCNTNT\tACCNTNTSPLITTIME",
        f"HDR\tQuickBooks Pro\tVersion 8\tRelease R1\t1\t{_us_date(today)}\t{stamp}\tN\t0",
        "!TIMEACT\tDATE\tJOB\tEMP\tITEM\tPITEM\tDURATION\tPROJ\tNOTE\tXFERTOPAYROLL\tBILLINGSTATUS",
    ]
    for _, _, _, day, job, emp, item, dur, note in acts:
        lines.append("\t".join(("TIMEACT", _us_date(day), job, emp, item, "", dur, "", note, "N", "0")))
    return "\r\n".join(lines) + "\r\n"


def filename(first_week: date, last_week: date, is_range: bool, names: list[str]) -> str:
    """timesheets-<range>.iif, tagged the way the CSV export tags its file."""
    if is_range or first_week != last_week:
        tag = f"{first_week.isoformat()}_{last_week.isoformat()}"
    else:
        tag = f"week-{weeks.week_number(first_week)}-{first_week.isoformat()}"
    if names:
        tag += "_" + "-".join(n.replace(" ", "") for n in names)[:40]
    return f"timesheets-{tag}.iif"
