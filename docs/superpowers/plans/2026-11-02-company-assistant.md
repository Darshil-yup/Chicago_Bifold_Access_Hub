# Company Assistant (version 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A chat box on the Hub dashboard and timesheet pages that answers quote-status, clock-hours, own-hours and weekly-report questions from live Hub data, with permission checks, an audit log and an optional local model as fallback parser.

**Architecture:** New package `access-hub/assistant/`. A pattern matcher turns a question into a `Request`; an optional local model (Ollama on 127.0.0.1) parses only what the matcher cannot. Code resolves names and dates, a guard checks permissions through the existing `Timesheet/access.py`, read-only lookups reuse the existing `timesheets.load_week` and the mirror store, and templates write the answer text. The model never writes numbers. One router is registered in `main.py` behind a guard so a fault in the package cannot stop the Hub.

**Tech Stack:** Python 3 (FastAPI, sqlite3, httpx already in requirements), vanilla JS for the widget, pytest, optional Ollama as the local model runner.

**Spec:** `docs/superpowers/specs/2026-11-02-company-assistant-design.md`

## Global Constraints

- Read-only: no lookup writes to timesheet, quote or Access data. The only writes are to `assistant.db` (log) and the three settings rows.
- No call to Access (ODBC) from the assistant; it reads the Hub's cache only (`timesheet.db`, mirror store, reminder store).
- The model runner is reached only at `http://127.0.0.1:11434`, with a 20-second timeout, one run at a time, `num_thread` capped (default 4), `keep_alive` 5 minutes. No outside service, no API key.
- The model output is accepted only as one JSON object with a `lookup` in `("quote_status", "clock_hours", "my_hours", "week_report")`; anything else is discarded.
- Numbers in an answer come only from lookups, formatted with `Timesheet.hoursfmt.hours_text`; the model never writes them.
- Dates: week starts Sunday (`Timesheet/weeks.py`); every answer repeats the date it understood as `Fri 30 Oct 2026`.
- Quote questions are allowed only for the dashboard owner session or the timesheet roles `Admin` and `Sales`.
- Fixed refusal texts (verbatim): `Quote questions are available to office staff.` and `You don't have access to other people's clock records.`
- Settings (stored with `Timesheet.db.set_setting`): `assistant_enabled` (default `0`), `assistant_model_enabled` (default `0`), `assistant_log_days` (default `90`). Off means the `ask` route returns 404 and the button is hidden.
- The existing Hub suite (1,198 tests) and Timesheet suite (131 tests) must pass unchanged. Do not edit existing behavior; the only edits to existing files are: `main.py` (guarded registration), `dashboard.html` and `timesheet.html` (one `<script>` tag each, plus the synced `module-src` copies), `deploy/installer/hub.spec` (one `collect_submodules` line).
- Git: commit only the files named in each task (`git add <paths>`, never `git add -A`: the working tree has many unrelated uncommitted changes). Commit messages carry no attribution lines.
- Do NOT build an update package, installer or delivery folder as part of this plan. Packaging is a separate step the owner asks for.
- Tests run from `access-hub`: `cd "D:\project\CHICAGO BIFOLD WEB\access-hub"` then `python -m pytest <file> -q`. The conftest points everything at temporary databases.

## File Structure

| File | Responsibility |
|---|---|
| `access-hub/assistant/__init__.py` | `register(app)` only (guarded router registration) |
| `access-hub/assistant/types.py` | `Asker`, `Request`, `Result`, `LOOKUPS` |
| `access-hub/assistant/settings.py` | the three settings, read and update |
| `access-hub/assistant/identity.py` | HTTP request -> `Asker` (worker token or dashboard cookie) |
| `access-hub/assistant/dates.py` | date phrase -> exact dates (`parse`, `find_phrase`) |
| `access-hub/assistant/interpret.py` | pattern matcher, model-output validation, `interpret()` |
| `access-hub/assistant/question_set.py` | the shared list of test questions with expected parses |
| `access-hub/assistant/resolve.py` | person phrase -> employee names |
| `access-hub/assistant/guard.py` | permission checks and fixed refusals |
| `access-hub/assistant/lookups_time.py` | `person_hours`, `week_report` (reuses `timesheets.load_week`) |
| `access-hub/assistant/lookups_quotes.py` | `quote_status`, `quote_counts_for_week` |
| `access-hub/assistant/freshness.py` | "as of" time from the mirror |
| `access-hub/assistant/answer.py` | templates: `Result` -> text, source line, options |
| `access-hub/assistant/audit.py` | `assistant.db` log: record, list, flag, purge |
| `access-hub/assistant/model_client.py` | local model call and validation of its reply |
| `access-hub/assistant/engine.py` | `ask()`: the whole flow |
| `access-hub/assistant/routes.py` | `/api/assistant/*` |
| `access-hub/static/assistant.js` | tiny loader: shows the button |
| `access-hub/static/assistant-panel.js` | the chat panel, loaded on first click |
| `access-hub/tools/score_assistant_model.py` | scores a real model against the question set |
| `access-hub/test_assistant_*.py` | tests (flat, like the rest of the suite) |

---

### Task 0: Branch and performance baseline

**Files:**
- Create: `access-hub/test_assistant_perf.py`
- Create: `.claude/assistant_perf_baseline.json` (output, not committed)

**Interfaces:**
- Produces: a skipped-unless-enabled pytest that times fixed existing endpoints; env `ASSISTANT_PERF_OUT=<json path>` records timings, env `ASSISTANT_PERF_BASELINE=<json path>` compares against a baseline.

- [ ] **Step 1: Create the branch**

```bash
cd "D:/project/CHICAGO BIFOLD WEB"
git checkout -b feature/company-assistant
```

- [ ] **Step 2: Write the timing test**

```python
"""
Times a fixed set of EXISTING Hub endpoints so the assistant can be shown not to slow them down.

  record a baseline:  ASSISTANT_PERF_OUT=../.claude/assistant_perf_baseline.json python -m pytest test_assistant_perf.py -q -s
  compare to it:      ASSISTANT_PERF_BASELINE=../.claude/assistant_perf_baseline.json python -m pytest test_assistant_perf.py -q -s

Skipped when neither variable is set, so the normal suite is unaffected.
"""
from __future__ import annotations

import json
import os
import statistics
import time
from datetime import date

import pytest
from fastapi.testclient import TestClient

import dashboard_auth
from main import app
from Timesheet import auth as ts_auth, db as tdb, weeks

RUNS = 30
OUT = os.getenv("ASSISTANT_PERF_OUT")
BASE = os.getenv("ASSISTANT_PERF_BASELINE")

pytestmark = pytest.mark.skipif(not (OUT or BASE), reason="set ASSISTANT_PERF_OUT or ASSISTANT_PERF_BASELINE")


def _client() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _endpoints() -> list[tuple[str, dict]]:
    tdb.init_db()
    ws = weeks.week_start(date.today()).isoformat()
    token = ts_auth.make_token("Perf Admin", "admin")
    hdr = {"Authorization": "Bearer " + token}
    return [
        ("/api/dashboard/timesheets/summary", {}),
        ("/api/inquiries?limit=50", {}),
        (f"/api/timesheet/week?employee=Perf%20Admin&week_start={ws}", hdr),
        ("/api/timesheet/clock/daily", hdr),
    ]


def _time(client: TestClient, path: str, headers: dict) -> dict | None:
    first = client.get(path, headers=headers)
    if first.status_code != 200:
        return None                                   # an endpoint that is not reachable in this setup is left out, not guessed at
    samples = []
    for _ in range(RUNS):
        t = time.perf_counter()
        client.get(path, headers=headers)
        samples.append((time.perf_counter() - t) * 1000)
    samples.sort()
    return {"p50_ms": round(statistics.median(samples), 2), "p95_ms": round(samples[int(RUNS * 0.95) - 1], 2)}


def test_timings():
    client = _client()
    got = {}
    for path, headers in _endpoints():
        r = _time(client, path, headers)
        if r:
            got[path] = r
    print(json.dumps(got, indent=2))
    assert got, "no endpoint answered 200; fix the endpoint list for this setup"
    if OUT:
        with open(OUT, "w", encoding="utf-8") as fh:
            json.dump(got, fh, indent=2)
    if BASE:
        with open(BASE, encoding="utf-8") as fh:
            base = json.load(fh)
        for path, now in got.items():
            if path in base:
                limit = max(base[path]["p50_ms"] * 1.2, base[path]["p50_ms"] + 15)
                assert now["p50_ms"] <= limit, f"{path}: p50 {now['p50_ms']} ms vs baseline {base[path]['p50_ms']} ms"
```

- [ ] **Step 3: Record the baseline on the untouched tree**

Run (PowerShell): `$env:ASSISTANT_PERF_OUT="../.claude/assistant_perf_baseline.json"; python -m pytest test_assistant_perf.py -q -s`
Expected: PASS, JSON printed with at least one endpoint.

- [ ] **Step 4: Commit**

```bash
git add access-hub/test_assistant_perf.py
git commit -m "test(assistant): endpoint timing baseline tool"
```

---

### Task 1: Types, settings, identity, test seed

**Files:**
- Create: `access-hub/assistant/__init__.py`, `types.py`, `settings.py`, `identity.py`
- Create: `access-hub/test_assistant_seed.py` (helpers, no tests)
- Test: `access-hub/test_assistant_core.py`

**Interfaces:**
- Produces: `types.Asker(name, role, source)`, `types.Request(lookup, person, date_phrase, quote_ref, text)`, `types.Result(kind, lookup, data, as_of, options)`, `types.LOOKUPS`; `settings.enabled() -> bool`, `settings.model_enabled() -> bool`, `settings.log_days() -> int`, `settings.snapshot() -> dict`, `settings.update(enabled=None, model_enabled=None, log_days=None) -> dict`; `identity.identify(http_request) -> Asker | None`; test helpers `seed_people(conn)`, `add_punch(...)`, `add_entry(...)`.

- [ ] **Step 1: Write the seed helper**

```python
# access-hub/test_assistant_seed.py  (helpers only; imported by the assistant tests)
from __future__ import annotations

from datetime import date

from Timesheet import weeks

PEOPLE = (("AC", "Chris Allen", "employee"), ("AB", "Chris Bell", "employee"), ("AM", "Maria Lopez", "supervisor"),
          ("AP", "Pat Smith", "employee"), ("AX", "Ann Admin", "admin"))


def seed_people(conn):
    """Five known workers; clears punches and entries first (like the other timesheet suites)."""
    with conn:
        conn.execute("DELETE FROM entries")
        conn.execute("DELETE FROM clock_events")
        conn.execute("DELETE FROM employees WHERE emp_id LIKE 'A%'")
        for n, (emp_id, name, role) in enumerate(PEOPLE):
            conn.execute("INSERT INTO employees (emp_id, name, role, active, contact_id) VALUES (?,?,?,?,?)",
                         (emp_id, name, role, 1, 9000 + n))


def add_punch(conn, employee, day: date, clock_in="07:00:00", clock_out="15:30:00", no_lunch=0, duration=8.0):
    with conn:
        conn.execute(
            "INSERT INTO clock_events (employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) VALUES (?,?,?,?,?,?,?)",
            (employee, day.isoformat(), f"{day.isoformat()}T{clock_in}" if clock_in else None,
             f"{day.isoformat()}T{clock_out}" if clock_out else None, no_lunch, duration, "2026-01-01T00:00:00"))


def add_entry(conn, employee, day: date, hours: float, job="TestJob", item="FAB"):
    """One timesheet line with `hours` on `day`'s column."""
    ws = weeks.week_start(day)
    cols = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
    vals = {c: 0 for c in cols}
    vals[cols[(day - ws).days]] = hours
    with conn:
        conn.execute(
            "INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, week_start, "
            "week_no, year, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"T{employee}{day.isoformat()}{job}", employee, job, item, "", *[vals[c] for c in cols], hours, ws.isoformat(),
             weeks.week_number(ws), ws.year, "", "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
```

- [ ] **Step 2: Write the failing tests**

```python
# access-hub/test_assistant_core.py
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import config
import dashboard_auth
from Timesheet import auth as ts_auth, db as tdb
from assistant import identity, settings
from assistant.types import LOOKUPS, Asker
from test_assistant_seed import seed_people


def test_settings_default_off_and_update():
    tdb.init_db()
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM settings WHERE key LIKE 'assistant_%'")
    finally:
        conn.close()
    assert settings.enabled() is False and settings.model_enabled() is False and settings.log_days() == 90
    settings.update(enabled=True, model_enabled=True, log_days=30)
    assert settings.enabled() is True and settings.model_enabled() is True and settings.log_days() == 30
    settings.update(enabled=False, model_enabled=False, log_days=90)
    assert settings.snapshot() == {"enabled": False, "model_enabled": False, "log_days": 90}


def test_log_days_is_clamped():
    settings.update(log_days=0)
    assert settings.log_days() == 1
    settings.update(log_days=99999)
    assert settings.log_days() == 365
    settings.update(log_days=90)


def _app():
    app = FastAPI()

    @app.get("/who")
    def who(request: Request):
        a = identity.identify(request)
        return None if a is None else {"name": a.name, "role": a.role, "source": a.source}
    return TestClient(app)


def test_worker_token_identifies_a_worker():
    tdb.init_db()
    conn = tdb.get_connection()
    try:
        seed_people(conn)
    finally:
        conn.close()
    r = _app().get("/who", headers={"Authorization": "Bearer " + ts_auth.make_token("Maria Lopez", "employee")})
    assert r.json() == {"name": "Maria Lopez", "role": "supervisor", "source": "worker"}


def test_inactive_worker_is_not_identified():
    conn = tdb.get_connection()
    try:
        seed_people(conn)
        with conn:
            conn.execute("UPDATE employees SET active = 0 WHERE name = 'Pat Smith'")
    finally:
        conn.close()
    r = _app().get("/who", headers={"Authorization": "Bearer " + ts_auth.make_token("Pat Smith", "employee")})
    assert r.json() is None


def test_dashboard_cookie_identifies_the_owner(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    c = _app()
    assert c.get("/who").json() is None
    cookie, _ = dashboard_auth.make_cookie_value()
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    assert c.get("/who").json() == {"name": "Hub owner", "role": "admin", "source": "dashboard"}


def test_lookups_constant():
    assert LOOKUPS == ("quote_status", "clock_hours", "my_hours", "week_report")
    assert Asker("a", "employee", "worker").source == "worker"
```

- [ ] **Step 3: Run to verify failure**

Run: `python -m pytest test_assistant_core.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant`).

- [ ] **Step 4: Implement**

```python
# access-hub/assistant/__init__.py
"""
Company Assistant: answers quote-status, clock-hours and weekly-report questions from live Hub data.
Importing this package is cheap and has no side effects; the router is attached by register().
"""
import logging

log = logging.getLogger("hub.assistant")


def register(app) -> bool:
    """Attach the router. Never raises: if the assistant cannot load, the Hub starts without it."""
    try:
        from .routes import router
        app.include_router(router)
        return True
    except Exception:  # noqa: BLE001 - a fault here must never stop the Hub
        log.exception("assistant disabled: could not load")
        return False
```

```python
# access-hub/assistant/types.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

LOOKUPS = ("quote_status", "clock_hours", "my_hours", "week_report")


@dataclass(frozen=True)
class Asker:
    name: str
    role: str       # raw role text ("employee", "admin", ...)
    source: str     # "worker" (timesheet token) or "dashboard" (owner cookie)


@dataclass(frozen=True)
class Request:
    lookup: str
    person: Optional[str] = None
    date_phrase: Optional[str] = None
    quote_ref: Optional[str] = None
    text: Optional[str] = None


@dataclass(frozen=True)
class Result:
    kind: str                                   # ok | not_found | ambiguous
    lookup: str = ""
    data: dict = field(default_factory=dict)
    as_of: Optional[str] = None
    options: tuple = ()
```

```python
# access-hub/assistant/settings.py
from __future__ import annotations

from Timesheet import db as tdb


def enabled() -> bool:
    return tdb.get_setting("assistant_enabled", "0") == "1"


def model_enabled() -> bool:
    return tdb.get_setting("assistant_model_enabled", "0") == "1"


def log_days() -> int:
    try:
        n = int(tdb.get_setting("assistant_log_days", "90"))
    except (TypeError, ValueError):
        n = 90
    return max(1, min(365, n))


def snapshot() -> dict:
    return {"enabled": enabled(), "model_enabled": model_enabled(), "log_days": log_days()}


def update(enabled=None, model_enabled=None, log_days=None) -> dict:
    if enabled is not None:
        tdb.set_setting("assistant_enabled", "1" if enabled else "0")
    if model_enabled is not None:
        tdb.set_setting("assistant_model_enabled", "1" if model_enabled else "0")
    if log_days is not None:
        tdb.set_setting("assistant_log_days", max(1, min(365, int(log_days))))
    return snapshot()
```

```python
# access-hub/assistant/identity.py
"""Who is asking: a signed-in timesheet worker (bearer token) or the dashboard owner (session cookie)."""
from __future__ import annotations

from typing import Optional

import dashboard_auth
from Timesheet import auth as ts_auth, db as tdb

from .types import Asker


def identify(request) -> Optional[Asker]:
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else None
    user = ts_auth.read_token(token)
    if user is not None:
        conn = tdb.get_connection()
        try:
            row = conn.execute("SELECT role, active FROM employees WHERE name = ?", (user["name"],)).fetchone()
        finally:
            conn.close()
        if row is not None and not row["active"]:
            return None
        role = (row["role"] if row is not None else user.get("role")) or "employee"
        if (user.get("role") or "").lower() == "admin":
            role = "admin"
        return Asker(user["name"], role, "worker")
    if dashboard_auth.auth_state(request)["allowed"]:
        return Asker("Hub owner", "admin", "dashboard")
    return None
```

- [ ] **Step 5: Run to verify pass**

Run: `python -m pytest test_assistant_core.py -q`
Expected: 5 passed.

- [ ] **Step 6: Commit**

```bash
git add access-hub/assistant/__init__.py access-hub/assistant/types.py access-hub/assistant/settings.py access-hub/assistant/identity.py access-hub/test_assistant_seed.py access-hub/test_assistant_core.py
git commit -m "feat(assistant): types, settings and asker identity"
```

---

### Task 2: Date phrases

**Files:**
- Create: `access-hub/assistant/dates.py`
- Test: `access-hub/test_assistant_dates.py`

**Interfaces:**
- Produces: `dates.DateError(ValueError)`, `dates.DateSpec(start: date, end: date, label: str)` with `.is_day`, `dates.parse(phrase: str, today: date) -> DateSpec` (raises `DateError`), `dates.find_phrase(text: str) -> str | None`, `dates.fmt(d: date) -> str` (`Fri 30 Oct 2026`).

- [ ] **Step 1: Write the failing tests** (today is Monday 2026-11-02 throughout)

```python
# access-hub/test_assistant_dates.py
from datetime import date

import pytest

from assistant import dates

TODAY = date(2026, 11, 2)       # a Monday; its week starts Sunday 2026-11-01


@pytest.mark.parametrize("phrase,start,end", [
    ("today", date(2026, 11, 2), date(2026, 11, 2)),
    ("yesterday", date(2026, 11, 1), date(2026, 11, 1)),
    ("last friday", date(2026, 10, 30), date(2026, 10, 30)),
    ("last monday", date(2026, 10, 26), date(2026, 10, 26)),          # strictly before today
    ("friday", date(2026, 10, 30), date(2026, 10, 30)),               # most recent Friday
    ("monday", date(2026, 11, 2), date(2026, 11, 2)),                 # today is Monday
    ("this monday", date(2026, 11, 2), date(2026, 11, 2)),
    ("this week", date(2026, 11, 1), date(2026, 11, 7)),
    ("last week", date(2026, 10, 25), date(2026, 10, 31)),
    ("2026-10-29", date(2026, 10, 29), date(2026, 10, 29)),
    ("10/29/2026", date(2026, 10, 29), date(2026, 10, 29)),
    ("10/29", date(2026, 10, 29), date(2026, 10, 29)),
    ("30 oct", date(2026, 10, 30), date(2026, 10, 30)),
    ("oct 30", date(2026, 10, 30), date(2026, 10, 30)),
    ("October 30th", date(2026, 10, 30), date(2026, 10, 30)),
    ("30 oct 2025", date(2025, 10, 30), date(2025, 10, 30)),
    ("dec 25", date(2025, 12, 25), date(2025, 12, 25)),               # no year: the most recent one, not a future one
])
def test_parse(phrase, start, end):
    spec = dates.parse(phrase, TODAY)
    assert (spec.start, spec.end) == (start, end)


def test_labels_repeat_the_date():
    assert dates.parse("last friday", TODAY).label == "Fri 30 Oct 2026"
    assert dates.parse("last week", TODAY).label == "the week Sun 25 Oct 2026 to Sat 31 Oct 2026"
    assert dates.parse("today", TODAY).is_day is True
    assert dates.parse("this week", TODAY).is_day is False


@pytest.mark.parametrize("phrase", ["this friday", "2026-12-25", "11/30/2026"])
def test_future_dates_are_refused(phrase):
    with pytest.raises(dates.DateError) as e:
        dates.parse(phrase, TODAY)
    assert "hasn't happened yet" in str(e.value)


@pytest.mark.parametrize("phrase", ["", "a while ago", "someday", "2026-02-30", "13/45"])
def test_unclear_dates_get_a_question_back(phrase):
    with pytest.raises(dates.DateError):
        dates.parse(phrase, TODAY)


@pytest.mark.parametrize("text,found", [
    ("what were chris's clock hours last friday", "last friday"),
    ("hours yesterday", "yesterday"),
    ("report for this week", "this week"),
    ("give me last week's report", "last week"),
    ("clock hours on friday 30 oct", "30 oct"),
    ("when did sam clock in on 2026-10-29", "2026-10-29"),
    ("show maria's punches on 10/29", "10/29"),
    ("hours on friday", "friday"),
    ("status of quote 1570", None),
])
def test_find_phrase(text, found):
    assert dates.find_phrase(text) == found


def test_every_weekday_last_x_is_in_the_past():
    for i in range(7):
        today = date(2026, 11, 2 + i)
        for name in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"):
            d = dates.parse("last " + name, today).start
            assert d < today and (today - d).days <= 7 and d.strftime("%A").lower() == name
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_dates.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.dates`).

- [ ] **Step 3: Implement**

```python
# access-hub/assistant/dates.py
"""
Date phrases in a question -> exact dates. Pure functions: `today` is always passed in, so nothing here reads the clock.
Weeks start on Sunday, as everywhere in the timesheet (Timesheet/weeks.py).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from Timesheet import weeks


class DateError(ValueError):
    """The phrase cannot be turned into a usable date; the message is shown to the asker."""


@dataclass(frozen=True)
class DateSpec:
    start: date
    end: date
    label: str

    @property
    def is_day(self) -> bool:
        return self.start == self.end


_FULL_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_MONTHS = {name: i + 1 for i, name in enumerate(_FULL_MONTHS)}
_MONTHS.update({name[:3]: i + 1 for i, name in enumerate(_FULL_MONTHS)})
_MONTHS["sept"] = 9
_FULL_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WEEKDAYS = {name: i for i, name in enumerate(_FULL_DAYS)}
_WEEKDAYS.update({name[:3]: i for i, name in enumerate(_FULL_DAYS)})

_WD = "|".join(_FULL_DAYS) + "|mon|tue|wed|thu|fri|sat|sun"
_MON = "|".join(_FULL_MONTHS) + "|sept|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec"

_PATTERNS = [
    re.compile(r"\b(?:last|this)\s+week\b"),
    re.compile(rf"\b(?:last|this)\s+(?:{_WD})\b"),
    re.compile(r"\b(?:yesterday|today)\b"),
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"),
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MON})\b(?:,?\s+\d{{4}})?"),
    re.compile(rf"\b(?:{_MON})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?:,?\s+\d{{4}})?"),
    re.compile(rf"\b(?:{_WD})\b"),
]


def fmt(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b %Y}"


def find_phrase(text: str) -> Optional[str]:
    """The first date phrase found in `text` (lower-cased), or None."""
    low = (text or "").lower()
    for pattern in _PATTERNS:
        m = pattern.search(low)
        if m:
            return m.group(0)
    return None


def _day(d: date) -> DateSpec:
    return DateSpec(d, d, fmt(d))


def _ymd(year, month: int, day: int, today: date) -> DateSpec:
    try:
        if year is None:
            d = date(today.year, month, day)
            if d > today:                                  # no year given: the most recent such date, never a future one
                d = date(today.year - 1, month, day)
        else:
            y = int(year)
            d = date(y + 2000 if y < 100 else y, month, day)
    except ValueError:
        raise DateError("That isn't a real date. Try 'last Friday', 'yesterday' or 'Oct 30'.")
    return _day(d)


def _parse(p: str, today: date) -> DateSpec:
    if p == "today":
        return _day(today)
    if p == "yesterday":
        return _day(today - timedelta(days=1))
    m = re.fullmatch(r"(last|this) week", p)
    if m:
        start = weeks.week_start(today) - (timedelta(days=7) if m.group(1) == "last" else timedelta(0))
        end = start + timedelta(days=6)
        return DateSpec(start, end, f"the week {fmt(start)} to {fmt(end)}")
    m = re.fullmatch(rf"(last|this) ({_WD})", p)
    if m:
        wd = _WEEKDAYS[m.group(2)]
        if m.group(1) == "last":
            delta = (today.weekday() - wd) % 7 or 7
            return _day(today - timedelta(days=delta))
        return _day(weeks.week_start(today) + timedelta(days=(wd + 1) % 7))
    if p in _WEEKDAYS:
        return _day(today - timedelta(days=(today.weekday() - _WEEKDAYS[p]) % 7))
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", p)
    if m:
        return _ymd(m.group(1), int(m.group(2)), int(m.group(3)), today)
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", p)
    if m:
        return _ymd(m.group(3), int(m.group(1)), int(m.group(2)), today)
    m = re.fullmatch(rf"(\d{{1,2}})(?:st|nd|rd|th)? ({_MON})\.?(?: (\d{{4}}))?", p)
    if m:
        return _ymd(m.group(3), _MONTHS[m.group(2)], int(m.group(1)), today)
    m = re.fullmatch(rf"({_MON})\.? (\d{{1,2}})(?:st|nd|rd|th)?(?: (\d{{4}}))?", p)
    if m:
        return _ymd(m.group(3), _MONTHS[m.group(1)], int(m.group(2)), today)
    raise DateError("I didn't understand that date. Try 'last Friday', 'yesterday' or 'Oct 30'.")


def parse(phrase: str, today: date) -> DateSpec:
    p = " ".join((phrase or "").lower().replace(",", " ").split())
    if not p:
        raise DateError("Which date do you mean? Try 'last Friday', 'yesterday' or 'Oct 30'.")
    spec = _parse(p, today)
    if spec.start > today:
        raise DateError(f"{spec.label} hasn't happened yet, so there is nothing to show.")
    return spec
```

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest test_assistant_dates.py -q`
Expected: all passed. If a case fails, fix `dates.py` (not the expectation) unless the expectation contradicts the Global Constraints.

- [ ] **Step 5: Commit**

```bash
git add access-hub/assistant/dates.py access-hub/test_assistant_dates.py
git commit -m "feat(assistant): date phrase parser"
```

---

### Task 3: Question matcher and the shared question set

**Files:**
- Create: `access-hub/assistant/interpret.py`, `access-hub/assistant/question_set.py`
- Test: `access-hub/test_assistant_interpret.py`

**Interfaces:**
- Consumes: `dates.find_phrase`, `types.Request`, `types.LOOKUPS`.
- Produces: `interpret.match(question) -> Request | None`, `interpret.validate(raw) -> Request | None`, `interpret.interpret(question, model_parse=None) -> Request | None` (`model_parse: Callable[[str], dict | None]`); `question_set.QUESTIONS: list[tuple[str, str | None, dict]]` = (question, expected lookup or None, expected non-empty fields).

- [ ] **Step 1: Write the shared question set**

```python
# access-hub/assistant/question_set.py
"""
Questions with the parse each must produce: (question, lookup or None, expected fields). Used by the matcher tests and by
tools/score_assistant_model.py (which scores a real model on the same list). A lookup of None means "not understood".
"""
QUESTIONS = [
    # quote_status
    ("What is the status of quote 1570?", "quote_status", {"quote_ref": "1570"}),
    ("quote #2353", "quote_status", {"quote_ref": "2353"}),
    ("Quote no. 1570 status", "quote_status", {"quote_ref": "1570"}),
    ("quote number 2044-26-44", "quote_status", {"quote_ref": "2044-26-44"}),
    ("status of the quote for Acme", "quote_status", {"text": "acme"}),
    ("quote for Acme Doors", "quote_status", {"text": "acme doors"}),
    ("what is the status of the Acme quote", "quote_status", {"text": "acme"}),
    ("what's happening with Acme?", "quote_status", {"text": "acme"}),
    ("did Acme answer?", "quote_status", {"text": "acme"}),
    ("did the Smith family reply", "quote_status", {"text": "smith family"}),
    ("quote for john@acme.com", "quote_status", {"text": "john@acme.com"}),
    ("john@acme.com", "quote_status", {"text": "john@acme.com"}),
    # clock_hours
    ("What were Chris's clock hours last Friday?", "clock_hours", {"person": "chris", "date_phrase": "last friday"}),
    ("chris's login hours yesterday", "clock_hours", {"person": "chris", "date_phrase": "yesterday"}),
    ("Show me Maria Lopez's punches on 30 Oct", "clock_hours", {"person": "maria lopez", "date_phrase": "30 oct"}),
    ("clock hours for Chris on Friday", "clock_hours", {"person": "chris", "date_phrase": "friday"}),
    ("when did Sam clock in on 2026-10-29", "clock_hours", {"person": "sam", "date_phrase": "2026-10-29"}),
    ("How many hours did Chris work last week?", "clock_hours", {"person": "chris", "date_phrase": "last week"}),
    ("pat's hours today", "clock_hours", {"person": "pat", "date_phrase": "today"}),
    ("what were Pat Smith's working hours on 10/29", "clock_hours", {"person": "pat smith", "date_phrase": "10/29"}),
    # my_hours
    ("how many hours did I work this week", "my_hours", {"date_phrase": "this week"}),
    ("my hours yesterday", "my_hours", {"date_phrase": "yesterday"}),
    ("What were my clock hours last Friday", "my_hours", {"date_phrase": "last friday"}),
    ("when did I clock in today", "my_hours", {"date_phrase": "today"}),
    # week_report
    ("report for this week", "week_report", {"date_phrase": "this week"}),
    ("weekly report", "week_report", {"date_phrase": "this week"}),
    ("give me last week's report", "week_report", {"date_phrase": "last week"}),
    ("summary for last week", "week_report", {"date_phrase": "last week"}),
    # not understood
    ("what is the weather", None, {}),
    ("tell me a joke", None, {}),
    ("hours", None, {}),
    ("Chris", None, {}),
    ("", None, {}),
]
```

- [ ] **Step 2: Write the failing tests**

```python
# access-hub/test_assistant_interpret.py
import pytest

from assistant import interpret
from assistant.question_set import QUESTIONS
from assistant.types import Request


@pytest.mark.parametrize("question,lookup,fields", QUESTIONS)
def test_matcher_on_the_question_set(question, lookup, fields):
    req = interpret.match(question)
    if lookup is None:
        assert req is None
        return
    assert req is not None and req.lookup == lookup
    for key, expected in fields.items():
        assert (getattr(req, key) or "").lower() == expected.lower(), f"{key} for {question!r}: {getattr(req, key)!r}"


def test_email_keeps_its_case_of_letters_in_the_text():
    assert interpret.match("quote for John@Acme.com").text == "John@Acme.com"


def test_validate_accepts_a_good_model_reply():
    req = interpret.validate({"lookup": "clock_hours", "person": "Chris", "date_phrase": "last friday", "quote_ref": None})
    assert req == Request("clock_hours", person="Chris", date_phrase="last friday")


@pytest.mark.parametrize("raw", [None, "text", [], {}, {"lookup": "delete_everything"}, {"lookup": "clock_hours"},
                                 {"lookup": "quote_status"}, {"lookup": "clock_hours", "person": 5}])
def test_validate_rejects_anything_else(raw):
    assert interpret.validate(raw) is None


def test_model_is_only_used_when_the_matcher_finds_nothing():
    calls = []

    def model(q):
        calls.append(q)
        return {"lookup": "quote_status", "text": "acme"}

    assert interpret.interpret("quote 1570", model).quote_ref == "1570"
    assert calls == []
    assert interpret.interpret("anything on acme corp lately", model).text == "acme"
    assert calls == ["anything on acme corp lately"]


def test_a_failing_model_means_not_understood():
    def boom(q):
        raise RuntimeError("down")

    assert interpret.interpret("anything on acme corp lately", boom) is None
    assert interpret.interpret("anything on acme corp lately", None) is None
```

- [ ] **Step 3: Run to verify failure**

Run: `python -m pytest test_assistant_interpret.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.interpret`).

- [ ] **Step 4: Implement**

```python
# access-hub/assistant/interpret.py
"""
Question text -> Request. The pattern matcher runs first; a local model (if one is supplied) is only asked when the matcher finds
nothing, and its reply is accepted only if it is a well-formed request. Dates and names stay as the user's words here; they are
resolved to exact values later (dates.py, resolve.py).
"""
from __future__ import annotations

import re
from typing import Callable, Optional

from . import dates
from .types import LOOKUPS, Request

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_QUOTE_REF = re.compile(r"\bquote\s*(?:#|no\.?|number)?\s*([\w-]*\d[\w-]*)", re.I)

_QUOTE_TEXT = [
    re.compile(r"quotes? (?:status )?(?:for|of|to) (?:the )?(?P<t>.+)"),
    re.compile(r"status of (?:the )?(?P<t>.+?) quotes?\b"),
    re.compile(r"(?:what'?s|what is) happening with (?:the )?(?P<t>.+?)(?: quotes?)?$"),
    re.compile(r"did (?:the )?(?P<t>.+?) (?:ever )?(?:answer|reply|respond|get back)"),
    re.compile(r"^(?:the )?(?P<t>.+?) quotes?$"),
]

_PERSON = [
    re.compile(r"(?P<p>[a-z][a-z.' -]*?)'s\s+(?:clock|login|log[- ]?in|punch\w*|working|work|hours|time)\b"),
    re.compile(r"(?:clock|login|log[- ]?in|punch\w*|hours|time)\s+(?:of|for)\s+(?P<p>[a-z][a-z.' -]*?)(?:\s+(?:on|at|during)\b|$)"),
    re.compile(r"when did\s+(?P<p>[a-z][a-z.' -]*?)\s+(?:clock|log|punch|come in|leave|arrive|start|finish)"),
    re.compile(r"how many hours did\s+(?P<p>[a-z][a-z.' -]*?)\s+(?:work|clock|log)"),
]

_FILLER = {"what", "were", "was", "is", "are", "the", "show", "me", "tell", "how", "many", "did", "does", "do", "please", "hours",
           "clock", "can", "you", "give", "get", "when", "and"}
_MY = re.compile(r"\b(?:my|i)\b")
_HOURS_WORDS = re.compile(r"\b(?:hours?|clock|clocked|worked|work|punch\w*|logged)\b")
_REPORT = re.compile(r"\b(?:report|summary|overview)\b")


def _clean_person(raw: str) -> Optional[str]:
    tokens = raw.split()
    while tokens and tokens[0] in _FILLER:
        tokens.pop(0)
    return " ".join(tokens) or None


def _quote_text(low: str) -> Optional[str]:
    for pattern in _QUOTE_TEXT:
        if pattern is _QUOTE_TEXT[-1] and not re.search(r"\bquotes?\b", low):
            continue
        m = pattern.search(low)
        if m:
            t = re.sub(r"^(?:the )", "", m.group("t").strip())
            t = re.sub(r" quotes?$", "", t).strip(" ?.!")
            if t:
                return t
    return None


def match(question: str) -> Optional[Request]:
    q = " ".join((question or "").split()).strip(" ?!.")
    if not q:
        return None
    low = q.lower()
    phrase = dates.find_phrase(low)

    m = _QUOTE_REF.search(q)
    if m:
        return Request("quote_status", quote_ref=m.group(1))
    email = _EMAIL.search(q)
    if email:
        return Request("quote_status", text=email.group(0))
    text = _quote_text(low)
    if text:
        return Request("quote_status", text=text)

    if _MY.search(low) and _HOURS_WORDS.search(low):
        return Request("my_hours", date_phrase=phrase)
    if _REPORT.search(low):
        return Request("week_report", date_phrase=phrase or "this week")

    rest = low.replace(phrase, " ") if phrase else low
    rest = re.sub(r"\b(?:on|at|for|during)\s*$", "", rest.strip()).strip()
    for pattern in _PERSON:
        m = pattern.search(rest)
        if m:
            person = _clean_person(m.group("p"))
            if person:
                return Request("clock_hours", person=person, date_phrase=phrase)
    return None


def validate(raw) -> Optional[Request]:
    """A model reply as a Request, or None when it is anything but a complete, well-formed request."""
    if not isinstance(raw, dict) or raw.get("lookup") not in LOOKUPS:
        return None

    def field(key):
        v = raw.get(key)
        if v is None:
            return None
        if not isinstance(v, str):
            return False
        return v.strip()[:120] or None

    values = {k: field(k) for k in ("person", "date_phrase", "quote_ref", "text")}
    if any(v is False for v in values.values()):
        return None
    req = Request(raw["lookup"], **values)
    if req.lookup == "clock_hours" and not req.person:
        return None
    if req.lookup == "quote_status" and not (req.quote_ref or req.text):
        return None
    return req


def interpret(question: str, model_parse: Optional[Callable[[str], Optional[dict]]] = None) -> Optional[Request]:
    req = match(question)
    if req is not None:
        return req
    if model_parse is None:
        return None
    try:
        return validate(model_parse(question))
    except Exception:  # noqa: BLE001 - a broken model must only mean "not understood"
        return None
```

- [ ] **Step 5: Run to verify pass**

Run: `python -m pytest test_assistant_interpret.py -q`
Expected: all passed. If a question-set case fails, adjust the pattern in `interpret.py`; change an expectation only if it contradicts the spec's examples.

- [ ] **Step 6: Commit**

```bash
git add access-hub/assistant/interpret.py access-hub/assistant/question_set.py access-hub/test_assistant_interpret.py
git commit -m "feat(assistant): question matcher, model-reply validation, question set"
```

---

### Task 4: Resolve people

**Files:**
- Create: `access-hub/assistant/resolve.py`
- Test: `access-hub/test_assistant_resolve.py`

**Interfaces:**
- Produces: `resolve.people(conn, phrase: str) -> list[str]` (active employee names matching the phrase; exact full name first, then first name, then any name token, then substring of 3+ characters).

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_assistant_resolve.py
import pytest

from Timesheet import db as tdb
from assistant import resolve
from test_assistant_seed import seed_people


@pytest.fixture()
def conn():
    tdb.init_db()
    c = tdb.get_connection()
    seed_people(c)
    yield c
    c.close()


def test_exact_full_name_wins(conn):
    assert resolve.people(conn, "chris allen") == ["Chris Allen"]
    assert resolve.people(conn, "Maria Lopez") == ["Maria Lopez"]


def test_first_name_can_be_ambiguous(conn):
    assert resolve.people(conn, "chris") == ["Chris Allen", "Chris Bell"]
    assert resolve.people(conn, "maria") == ["Maria Lopez"]


def test_last_name_and_substring(conn):
    assert resolve.people(conn, "lopez") == ["Maria Lopez"]
    assert resolve.people(conn, "smi") == ["Pat Smith"]


def test_unknown_and_too_short(conn):
    assert resolve.people(conn, "zed") == []
    assert resolve.people(conn, "c") == []
    assert resolve.people(conn, "") == []


def test_inactive_workers_are_not_offered(conn):
    with conn:
        conn.execute("UPDATE employees SET active = 0 WHERE name = 'Chris Bell'")
    assert resolve.people(conn, "chris") == ["Chris Allen"]


def test_dots_and_case_do_not_matter(conn):
    with conn:
        conn.execute("INSERT INTO employees (emp_id, name, role, active) VALUES ('AZ', 'Sunil S.', 'employee', 1)")
    try:
        assert resolve.people(conn, "SUNIL S") == ["Sunil S."]
    finally:
        with conn:
            conn.execute("DELETE FROM employees WHERE emp_id = 'AZ'")
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_resolve.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.resolve`).

- [ ] **Step 3: Implement**

```python
# access-hub/assistant/resolve.py
"""A name as typed in a question -> the matching active employee names (zero, one, or several for 'which one?')."""
from __future__ import annotations


def _norm(text: str) -> str:
    return " ".join((text or "").lower().replace(".", " ").split())


def people(conn, phrase: str) -> list[str]:
    key = _norm(phrase)
    if len(key) < 2:
        return []
    names = [r["name"] for r in conn.execute("SELECT name FROM employees WHERE active = 1 ORDER BY name COLLATE NOCASE")]
    exact = [n for n in names if _norm(n) == key]
    if exact:
        return exact
    first = [n for n in names if _norm(n).startswith(key + " ")]
    if first:
        return first
    token = [n for n in names if key in _norm(n).split()]
    if token:
        return token
    return [n for n in names if len(key) >= 3 and key in _norm(n)]
```

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest test_assistant_resolve.py -q`
Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add access-hub/assistant/resolve.py access-hub/test_assistant_resolve.py
git commit -m "feat(assistant): resolve worker names"
```

---

### Task 5: Guard and the permission matrix

**Files:**
- Create: `access-hub/assistant/guard.py`
- Test: `access-hub/test_assistant_guard.py`

**Interfaces:**
- Consumes: `Timesheet.access` (`can_view`, `role_name`, `CLOCK`, `TIME`, `TIMEOFF`), `types.Asker`.
- Produces: `guard.REFUSE_QUOTES`, `REFUSE_OTHERS_CLOCK`, `REFUSE_OTHERS_TIME`, `REFUSE_SELF`, `REFUSE_REPORT`, `REFUSE_UNKNOWN` (strings); `guard.can_ask_quotes(asker) -> bool`; `guard.allowed_others(conn, asker, week: date, today=None) -> bool`; `guard.check(conn, asker, lookup: str, *, employee=None, week=None, today=None) -> str | None` (None = allowed, else the fixed refusal); `guard.report_sections(conn, asker, week, today=None) -> {"clock": bool, "timeoff": bool, "quotes": bool}`.

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_assistant_guard.py
from datetime import date, timedelta

import pytest

from Timesheet import access as ts_access, db as tdb, weeks
from assistant import guard
from assistant.types import Asker

TODAY = date(2026, 11, 2)
THIS_WEEK = weeks.week_start(TODAY)
LAST_WEEK = THIS_WEEK - timedelta(days=7)


@pytest.fixture(autouse=True)
def workbook_defaults(monkeypatch):
    """The matrix is tested against the workbook defaults, not whatever the copied dev database holds."""
    monkeypatch.setattr(ts_access, "role_defaults", lambda conn, role: {
        (r, p): v for r, perms in ts_access._DEFAULTS[ts_access.role_name(role)].items() for p, v in perms.items()})
    monkeypatch.setattr(ts_access, "overrides_for", lambda conn, employee: {})


@pytest.fixture()
def conn():
    tdb.init_db()
    c = tdb.get_connection()
    yield c
    c.close()


def worker(role, name="Pat Smith"):
    return Asker(name, role, "worker")


OWNER = Asker("Hub owner", "admin", "dashboard")

# (role, can ask quotes, can see others' clock+time, can run the weekly report)
MATRIX = [
    ("employee", False, False, False),
    ("supervisor", False, True, True),
    ("accountant", False, True, True),
    ("sales", True, False, False),
    ("data entry", False, False, False),
    ("admin", True, True, True),
]


@pytest.mark.parametrize("role,quotes,others,report", MATRIX)
def test_matrix(conn, role, quotes, others, report):
    a = worker(role)
    assert guard.can_ask_quotes(a) is quotes
    assert (guard.check(conn, a, "quote_status") is None) is quotes
    assert guard.allowed_others(conn, a, THIS_WEEK, TODAY) is others
    assert (guard.check(conn, a, "clock_hours", employee="Chris Allen", week=THIS_WEEK, today=TODAY) is None) is others
    assert (guard.check(conn, a, "week_report", week=THIS_WEEK, today=TODAY) is None) is report
    # everybody may see their own hours, this week and earlier ones
    assert guard.check(conn, a, "my_hours", employee="Pat Smith", week=THIS_WEEK, today=TODAY) is None
    assert guard.check(conn, a, "my_hours", employee="Pat Smith", week=LAST_WEEK, today=TODAY) is None


def test_fixed_refusal_texts(conn):
    a = worker("employee")
    assert guard.check(conn, a, "quote_status") == "Quote questions are available to office staff."
    assert guard.check(conn, a, "clock_hours", employee="Chris Allen", week=THIS_WEEK, today=TODAY) == \
        "You don't have access to other people's clock records."


def test_owner_may_do_everything(conn):
    assert guard.check(conn, OWNER, "quote_status") is None
    assert guard.check(conn, OWNER, "clock_hours", employee="Chris Allen", week=LAST_WEEK, today=TODAY) is None
    assert guard.check(conn, OWNER, "week_report", week=LAST_WEEK, today=TODAY) is None
    assert guard.allowed_others(conn, OWNER, LAST_WEEK, TODAY) is True


def test_per_worker_override_applies_to_the_current_week_only(conn, monkeypatch):
    monkeypatch.setattr(ts_access, "overrides_for", lambda c, employee: (
        {(ts_access.CLOCK, "ViewCurrent"): (1, 1), (ts_access.TIME, "ViewCurrent"): (1, 1)} if employee == "Pat Smith" else {}))
    a = worker("employee")
    assert guard.check(conn, a, "clock_hours", employee="Chris Allen", week=THIS_WEEK, today=TODAY) is None
    assert guard.check(conn, a, "clock_hours", employee="Chris Allen", week=LAST_WEEK, today=TODAY) is not None


def test_self_is_compared_without_regard_to_case(conn):
    a = worker("employee", "Pat Smith")
    assert guard.check(conn, a, "clock_hours", employee="pat smith", week=THIS_WEEK, today=TODAY) is None


def test_the_owner_passes_my_hours_here_and_the_engine_asks_for_a_name(conn):
    assert guard.check(conn, OWNER, "my_hours", employee=None, week=THIS_WEEK, today=TODAY) is None


def test_report_sections_follow_the_asker(conn):
    sup = guard.report_sections(conn, worker("supervisor"), THIS_WEEK, TODAY)
    assert sup == {"clock": True, "timeoff": True, "quotes": False}
    adm = guard.report_sections(conn, worker("admin"), THIS_WEEK, TODAY)
    assert adm == {"clock": True, "timeoff": True, "quotes": True}


def test_unknown_lookup_is_refused(conn):
    assert guard.check(conn, OWNER, "drop_tables") is not None
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_guard.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.guard`).

- [ ] **Step 3: Implement**

```python
# access-hub/assistant/guard.py
"""
Who may ask what. Runs BEFORE any lookup reads data. Timesheet data goes through Timesheet/access.py, so the role defaults from
Access and the per-worker overrides all apply. Quote questions: the dashboard owner, or the timesheet roles Admin and Sales.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from Timesheet import access as ts_access

from .types import Asker

REFUSE_QUOTES = "Quote questions are available to office staff."
REFUSE_OTHERS_CLOCK = "You don't have access to other people's clock records."
REFUSE_OTHERS_TIME = "You don't have access to other people's timesheets."
REFUSE_SELF = "You don't have access to your own clock records or timesheet for that week."
REFUSE_REPORT = "The weekly report is available to supervisors, accountants and admins."
REFUSE_UNKNOWN = "I can't answer that."

_QUOTE_ROLES = ("Admin", "Sales")


def _owner(asker: Asker) -> bool:
    return asker.source == "dashboard"


def can_ask_quotes(asker: Asker) -> bool:
    return _owner(asker) or ts_access.role_name(asker.role) in _QUOTE_ROLES


def _view(conn, asker: Asker, resource: str, *, others: bool, week: Optional[date], today: Optional[date]) -> bool:
    return ts_access.can_view(conn, asker.name, asker.role, resource, others=others, week=week, today=today)


def allowed_others(conn, asker: Asker, week: date, today: Optional[date] = None) -> bool:
    """May this asker see OTHER people's clock records and timesheets for that week?"""
    if _owner(asker):
        return True
    return (_view(conn, asker, ts_access.CLOCK, others=True, week=week, today=today)
            and _view(conn, asker, ts_access.TIME, others=True, week=week, today=today))


def check(conn, asker: Asker, lookup: str, *, employee: Optional[str] = None, week: Optional[date] = None,
          today: Optional[date] = None) -> Optional[str]:
    """None when allowed, otherwise the fixed refusal text."""
    if lookup == "quote_status":
        return None if can_ask_quotes(asker) else REFUSE_QUOTES
    if lookup == "week_report":
        if _owner(asker) or _view(conn, asker, ts_access.TIME, others=True, week=week, today=today):
            return None
        return REFUSE_REPORT
    if lookup in ("clock_hours", "my_hours"):
        if _owner(asker):
            return None
        others = bool(employee) and employee.strip().lower() != asker.name.strip().lower()
        if not _view(conn, asker, ts_access.CLOCK, others=others, week=week, today=today):
            return REFUSE_OTHERS_CLOCK if others else REFUSE_SELF
        if not _view(conn, asker, ts_access.TIME, others=others, week=week, today=today):
            return REFUSE_OTHERS_TIME if others else REFUSE_SELF
        return None
    return REFUSE_UNKNOWN


def report_sections(conn, asker: Asker, week: date, today: Optional[date] = None) -> dict:
    """Which parts of the weekly report this asker may see (logged hours are always included once the report is allowed)."""
    if _owner(asker):
        return {"clock": True, "timeoff": True, "quotes": True}
    return {"clock": _view(conn, asker, ts_access.CLOCK, others=True, week=week, today=today),
            "timeoff": _view(conn, asker, ts_access.TIMEOFF, others=True, week=week, today=today),
            "quotes": can_ask_quotes(asker)}
```

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest test_assistant_guard.py -q`
Expected: all passed (6 matrix cases plus 7 others).

- [ ] **Step 5: Commit**

```bash
git add access-hub/assistant/guard.py access-hub/test_assistant_guard.py
git commit -m "feat(assistant): permission guard and matrix tests"
```

---

### Task 6: Timesheet lookups

**Files:**
- Create: `access-hub/assistant/lookups_time.py`
- Test: `access-hub/test_assistant_lookups_time.py`

**Interfaces:**
- Consumes: `Timesheet.timesheets.load_week(employee, week_start, *, conn)`, `Timesheet.db.DAY_COLUMNS`, `dates.DateSpec`.
- Produces:
  - `lookups_time.person_hours(conn, employee: str, spec: DateSpec) -> Result` with `kind="ok"`, `lookup="person_hours"`; for a day `data = {"span": "day", "employee", "day": iso, "clock_in": iso|None, "clock_out": iso|None, "lunch_taken": bool, "clocked": float, "logged": float, "paid": float}`; for a week `data = {"span": "week", "employee", "week_start": iso, "days": [{"date": iso, "weekday": "Sun", "logged": f, "clocked": f, "paid": f}] (7 items), "logged_total", "clocked_total", "paid_total"}`.
  - `lookups_time.week_report(conn, week_start: date, sections: dict, quotes_counts: dict | None = None) -> Result` with `lookup="week_report"`, `data = {"week_start": iso, "rows": [{"employee", "logged", "clocked": f|None, "paid": f|None, "time_off": f|None}], "totals": {"logged", "clocked": f|None, "paid": f|None}, "quotes": {"total": int, "by_status": {name: n}} | None}`.

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_assistant_lookups_time.py
from datetime import date

import pytest

from Timesheet import db as tdb
from assistant import dates, lookups_time
from test_assistant_seed import add_entry, add_punch, seed_people

TODAY = date(2026, 11, 2)
FRI = date(2026, 10, 30)


@pytest.fixture()
def conn():
    tdb.init_db()
    c = tdb.get_connection()
    seed_people(c)
    add_punch(c, "Chris Allen", FRI)                       # 07:00-15:30, lunch taken, 8.0 h
    add_entry(c, "Chris Allen", FRI, 8.0)
    add_punch(c, "Maria Lopez", FRI, "08:00:00", "16:30:00")
    add_entry(c, "Maria Lopez", FRI, 7.5)
    yield c
    c.close()


def test_day_with_punch_and_hours(conn):
    r = lookups_time.person_hours(conn, "Chris Allen", dates.parse("last friday", TODAY))
    assert r.kind == "ok"
    d = r.data
    assert (d["span"], d["employee"], d["day"]) == ("day", "Chris Allen", "2026-10-30")
    assert d["clock_in"] == "2026-10-30T07:00:00" and d["clock_out"] == "2026-10-30T15:30:00"
    assert (d["clocked"], d["logged"], d["paid"]) == (8.0, 8.0, 8.0)
    assert d["lunch_taken"] is True


def test_paid_hours_follow_the_lesser_rule(conn):
    r = lookups_time.person_hours(conn, "Maria Lopez", dates.parse("last friday", TODAY))
    assert r.data["logged"] == 7.5 and r.data["clocked"] == 8.0 and r.data["paid"] == 7.5


def test_day_without_a_record(conn):
    r = lookups_time.person_hours(conn, "Pat Smith", dates.parse("last friday", TODAY))
    assert r.kind == "ok" and r.data["clock_in"] is None and r.data["logged"] == 0 and r.data["paid"] == 0


def test_open_punch(conn):
    add_punch(conn, "Pat Smith", FRI, "07:10:00", None, duration=None)
    r = lookups_time.person_hours(conn, "Pat Smith", dates.parse("last friday", TODAY))
    assert r.data["clock_in"] == "2026-10-30T07:10:00" and r.data["clock_out"] is None


def test_week(conn):
    r = lookups_time.person_hours(conn, "Chris Allen", dates.parse("last week", TODAY))
    d = r.data
    assert d["span"] == "week" and d["week_start"] == "2026-10-25" and len(d["days"]) == 7
    fri = d["days"][5]
    assert fri["date"] == "2026-10-30" and fri["weekday"] == "Fri" and fri["logged"] == 8.0
    assert d["logged_total"] == 8.0 and d["paid_total"] == 8.0


def test_week_report_all_sections(conn):
    r = lookups_time.week_report(conn, date(2026, 10, 25), {"clock": True, "timeoff": True, "quotes": False})
    rows = {x["employee"]: x for x in r.data["rows"]}
    assert rows["Chris Allen"]["logged"] == 8.0 and rows["Chris Allen"]["paid"] == 8.0 and rows["Chris Allen"]["time_off"] == 0.0
    assert rows["Maria Lopez"]["paid"] == 7.5
    assert r.data["totals"]["logged"] == 15.5 and r.data["totals"]["paid"] == 15.5
    assert r.data["quotes"] is None


def test_week_report_hides_clock_and_timeoff_without_permission(conn):
    r = lookups_time.week_report(conn, date(2026, 10, 25), {"clock": False, "timeoff": False, "quotes": False})
    row = r.data["rows"][0]
    assert row["clocked"] is None and row["paid"] is None and row["time_off"] is None
    assert r.data["totals"]["clocked"] is None and r.data["totals"]["paid"] is None
    assert r.data["totals"]["logged"] == 15.5


def test_week_report_with_quote_counts(conn):
    counts = {"total": 3, "by_status": {"Approved": 1, "Pending": 2}}
    r = lookups_time.week_report(conn, date(2026, 10, 25), {"clock": True, "timeoff": True, "quotes": True}, counts)
    assert r.data["quotes"] == counts


def test_week_report_empty_week(conn):
    r = lookups_time.week_report(conn, date(2026, 6, 7), {"clock": True, "timeoff": True, "quotes": False})
    assert r.data["rows"] == [] and r.data["totals"]["logged"] == 0
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_lookups_time.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.lookups_time`).

- [ ] **Step 3: Implement**

```python
# access-hub/assistant/lookups_time.py
"""
Read-only timesheet lookups. They reuse timesheets.load_week, the same code the timesheet screens use, so the numbers (including the
"lesser of logged and clocked" paid-hours rule) are exactly what the screens show.
"""
from __future__ import annotations

from datetime import date, timedelta

from Timesheet import db as tdb, timesheets, weeks

from .dates import DateSpec
from .types import Result

_COLS = tdb.DAY_COLUMNS


def _r(v) -> float:
    return round(float(v or 0.0), 2)


def person_hours(conn, employee: str, spec: DateSpec) -> Result:
    ws = weeks.week_start(spec.start)
    data = timesheets.load_week(employee, ws, conn=conn)
    if spec.is_day:
        col = _COLS[(spec.start - ws).days]
        punch = (data.get("punches") or {}).get(col) or {}
        row = conn.execute("SELECT no_lunch FROM clock_events WHERE employee = ? AND work_date = ?",
                           (employee, spec.start.isoformat())).fetchone()
        return Result("ok", "person_hours", {
            "span": "day", "employee": employee, "day": spec.start.isoformat(),
            "clock_in": punch.get("clock_in"), "clock_out": punch.get("clock_out"),
            "lunch_taken": not bool(row["no_lunch"]) if row is not None else True,
            "clocked": _r((data.get("clocked_daily") or {}).get(col)),
            "logged": _r((data.get("logged_daily") or {}).get(col)),
            "paid": _r((data.get("paid_daily") or {}).get(col)),
        })
    days = []
    for i, col in enumerate(_COLS):
        d = ws + timedelta(days=i)
        days.append({"date": d.isoformat(), "weekday": f"{d:%a}",
                     "logged": _r((data.get("logged_daily") or {}).get(col)),
                     "clocked": _r((data.get("clocked_daily") or {}).get(col)),
                     "paid": _r((data.get("paid_daily") or {}).get(col))})
    return Result("ok", "person_hours", {
        "span": "week", "employee": employee, "week_start": ws.isoformat(), "days": days,
        "logged_total": _r(data.get("logged_total")), "clocked_total": _r(data.get("clocked_total")),
        "paid_total": _r(data.get("paid_total"))})


def week_report(conn, week_start: date, sections: dict, quotes_counts=None) -> Result:
    data = timesheets.load_week("__all__", week_start, conn=conn)
    clock, timeoff = bool(sections.get("clock")), bool(sections.get("timeoff"))
    rows = []
    for name, info in sorted((data.get("by_employee") or {}).items(), key=lambda kv: kv[0].lower()):
        off = sum((info.get("paid_time_off_daily") or {}).values()) + sum((info.get("unpaid_daily") or {}).values())
        rows.append({
            "employee": name,
            "logged": _r(info.get("logged_total")),
            "clocked": _r(info.get("clocked_total")) if clock else None,
            "paid": _r(info.get("paid_total")) if clock else None,
            "time_off": _r(off) if timeoff else None,
        })
    totals = {"logged": _r(sum(r["logged"] for r in rows)),
              "clocked": _r(sum(r["clocked"] for r in rows)) if clock else None,
              "paid": _r(sum(r["paid"] for r in rows)) if clock else None}
    return Result("ok", "week_report", {"week_start": week_start.isoformat(), "rows": rows, "totals": totals,
                                         "quotes": quotes_counts if sections.get("quotes") else None})
```

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest test_assistant_lookups_time.py -q`
Expected: all passed. If a `week_report` test fails on the shape returned by `load_week("__all__")`, print `timesheets.load_week("__all__", date(2026,10,25), conn=conn)["by_employee"]` and adapt the key names inside `week_report` (this function owns that mapping; the `data` contract above stays).

- [ ] **Step 5: Commit**

```bash
git add access-hub/assistant/lookups_time.py access-hub/test_assistant_lookups_time.py
git commit -m "feat(assistant): timesheet lookups reusing load_week"
```

---

### Task 7: Quote lookup and freshness

**Files:**
- Create: `access-hub/assistant/lookups_quotes.py`, `access-hub/assistant/freshness.py`
- Test: `access-hub/test_assistant_lookups_quotes.py`

**Interfaces:**
- Consumes: `mirror_store().get_inquiry(ref)`, `.get_inquiries(q=, limit=, dnc="all")`, `.get_meta(key)`; `mailer.reminder_store.get_reminder_states(ids)`, `get_followup_series_by_ref(ref)`; `mailer.quote_response.list_responses(inquiry_id, limit)`.
- Produces:
  - `lookups_quotes.quote_status(req, *, store=None, reminders=None, responses=None) -> Result`. `ok` data: `{"number", "id", "date", "customer", "company", "email", "status", "job", "dnc": bool, "reminder": "on"|"paused"|"off", "sent_count": int|None, "max_count": int|None, "next_due": str|None, "last_answer": {"label", "at", "note"} | None}`. `not_found` data: `{"what": "quote", "query": str}`. `ambiguous` data: `{"what": "quote", "query": str, "total": int}`, `options` = tuple of `{"number", "date", "job", "status"}` (newest first, at most 8).
  - `lookups_quotes.quote_counts_for_week(week_start: date, store=None) -> {"total": int, "by_status": {str: int}}` (quotes whose `inquiry_date` is within the week).
  - `freshness.refreshed_at(store=None) -> str | None` (local `7:05 PM, Mon 2 Nov`, from mirror meta `jobs_synced_at`).

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_assistant_lookups_quotes.py
from datetime import date

from assistant import freshness, lookups_quotes
from assistant.types import Request

Q1570 = {"inquiry_id": 1570, "inquiry_number": "2044-26-44", "inquiry_date": "2026-10-12", "customer_name": "Jo Smith",
         "customer_company": "Acme Doors", "customer_email": "jo@acme.com", "status_name": "Pending", "project_info": "Lobby doors",
         "job_site_name": "HQ", "do_not_contact": 0}
Q2353 = dict(Q1570, inquiry_id=2353, inquiry_number="2053-26-50", inquiry_date="2026-10-28", status_name="Approved",
             project_info="Warehouse doors")
OTHER = dict(Q1570, inquiry_id=9, inquiry_number="1-26-1", customer_name="Zed", customer_company="Zed Co", customer_email="z@z.com",
             project_info="x", inquiry_date="2026-01-01")


class FakeStore:
    def __init__(self, items):
        self.items = items

    def get_inquiry(self, ref):
        ref = str(ref)
        for it in self.items:
            if str(it["inquiry_id"]) == ref or it["inquiry_number"] == ref:
                return it
        return None

    def get_inquiries(self, q="", limit=50, dnc="exclude", **kw):
        ql = q.lower()
        hit = [i for i in self.items if ql in " ".join(str(i.get(k, "")) for k in
               ("inquiry_number", "customer_name", "customer_company", "customer_email", "project_info")).lower()]
        hit.sort(key=lambda i: i["inquiry_date"], reverse=True)
        return {"items": hit[:limit] if limit else hit, "total": len(hit)}

    def get_meta(self, key, default=None):
        return "2026-11-02T19:05:00+00:00" if key == "jobs_synced_at" else default


class FakeReminders:
    def __init__(self, state="on"):
        self.state = state

    def get_reminder_states(self, ids):
        return {i: self.state for i in ids}

    def get_followup_series_by_ref(self, ref):
        return {"sent_count": 2, "max_count": 5, "next_due": "2026-11-12 09:00:00", "status": "active"}


class FakeResponses:
    def __init__(self, rows):
        self.rows = rows

    def list_responses(self, inquiry_id, limit=20, db_path=None):
        return self.rows[:limit]


def run(req, items=(Q1570, Q2353, OTHER), state="on", rows=()):
    return lookups_quotes.quote_status(req, store=FakeStore(list(items)), reminders=FakeReminders(state), responses=FakeResponses(list(rows)))


def test_by_quote_number_and_by_id():
    for ref in ("2044-26-44", "1570"):
        r = run(Request("quote_status", quote_ref=ref))
        assert r.kind == "ok" and r.data["id"] == 1570 and r.data["status"] == "Pending"
        assert r.data["customer"] == "Jo Smith" and r.data["company"] == "Acme Doors" and r.data["date"] == "2026-10-12"
        assert r.data["reminder"] == "on" and (r.data["sent_count"], r.data["max_count"]) == (2, 5)


def test_by_customer_when_only_one_matches():
    r = run(Request("quote_status", text="zed"))
    assert r.kind == "ok" and r.data["id"] == 9


def test_by_email():
    r = run(Request("quote_status", text="z@z.com"))
    assert r.kind == "ok" and r.data["email"] == "z@z.com"


def test_several_matches_ask_which_one_newest_first():
    r = run(Request("quote_status", text="acme"))
    assert r.kind == "ambiguous" and r.data["total"] == 2
    assert [o["number"] for o in r.options] == ["2053-26-50", "2044-26-44"]
    assert r.options[0] == {"number": "2053-26-50", "date": "2026-10-28", "job": "Warehouse doors", "status": "Approved"}


def test_not_found():
    r = run(Request("quote_status", quote_ref="99999"))
    assert r.kind == "not_found" and r.data == {"what": "quote", "query": "99999"}
    r = run(Request("quote_status", text="nobody"))
    assert r.kind == "not_found" and r.data["query"] == "nobody"


def test_do_not_contact_is_reported():
    dnc = dict(Q1570, do_not_contact=1)
    r = run(Request("quote_status", quote_ref="1570"), items=(dnc,))
    assert r.data["dnc"] is True


def test_last_customer_answer():
    row = {"option_label": "Remind me in 1 week", "created_at": "2026-10-20 10:00:00", "note": "call after the 25th"}
    r = run(Request("quote_status", quote_ref="1570"), rows=(row,))
    assert r.data["last_answer"] == {"label": "Remind me in 1 week", "at": "2026-10-20 10:00:00", "note": "call after the 25th"}
    assert run(Request("quote_status", quote_ref="1570")).data["last_answer"] is None


def test_no_reminder_schedule():
    class NoSeries(FakeReminders):
        def get_followup_series_by_ref(self, ref):
            return None

        def get_reminder_states(self, ids):
            return {}
    r = lookups_quotes.quote_status(Request("quote_status", quote_ref="1570"), store=FakeStore([Q1570]),
                                    reminders=NoSeries(), responses=FakeResponses([]))
    assert r.data["reminder"] == "off" and r.data["sent_count"] is None


def test_quote_counts_for_week():
    counts = lookups_quotes.quote_counts_for_week(date(2026, 10, 25), store=FakeStore([Q1570, Q2353, OTHER]))
    assert counts == {"total": 1, "by_status": {"Approved": 1}}


def test_freshness_formats_the_mirror_time():
    text = freshness.refreshed_at(FakeStore([]))
    assert text and ("AM" in text or "PM" in text)


def test_freshness_is_none_without_a_refresh():
    class Empty(FakeStore):
        def get_meta(self, key, default=None):
            return default
    assert freshness.refreshed_at(Empty([])) is None
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_lookups_quotes.py -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement**

```python
# access-hub/assistant/freshness.py
"""When the Hub last refreshed its copy of Access, for the 'as of' part of an answer."""
from __future__ import annotations

from datetime import datetime
from typing import Optional


def refreshed_at(store=None) -> Optional[str]:
    try:
        if store is None:
            from mirror.store import mirror_store
            store = mirror_store()
        raw = store.get_meta("jobs_synced_at")
        if not raw:
            return None
        local = datetime.fromisoformat(str(raw)).astimezone()
        return f"{local:%I:%M %p}".lstrip("0") + f", {local:%a} {local.day} {local:%b}"
    except Exception:  # noqa: BLE001 - freshness is a nicety; an answer must not fail because of it
        return None
```

```python
# access-hub/assistant/lookups_quotes.py
"""Read-only quote lookup, from the Hub's mirror of Access (never Access itself)."""
from __future__ import annotations

from datetime import date, timedelta

from .types import Request, Result

MAX_OPTIONS = 8


def _stores(store, reminders, responses):
    if store is None:
        from mirror.store import mirror_store
        store = mirror_store()
    if reminders is None:
        from mailer import reminder_store as reminders
    if responses is None:
        from mailer import quote_response as responses
    return store, reminders, responses


def _option(it: dict) -> dict:
    return {"number": it.get("inquiry_number") or str(it.get("inquiry_id")), "date": (it.get("inquiry_date") or "")[:10],
            "job": (it.get("project_info") or it.get("job_site_name") or "").strip(), "status": it.get("status_name") or ""}


def _detail(it: dict, reminders, responses) -> dict:
    iid = int(it["inquiry_id"])
    state = (reminders.get_reminder_states([iid]) or {}).get(iid, "off")
    series = reminders.get_followup_series_by_ref(str(iid)) or {}
    rows = responses.list_responses(iid, limit=1) or []
    last = ({"label": rows[0].get("option_label") or "", "at": str(rows[0].get("created_at") or ""), "note": rows[0].get("note") or ""}
            if rows else None)
    return {"number": it.get("inquiry_number") or str(iid), "id": iid, "date": (it.get("inquiry_date") or "")[:10],
            "customer": it.get("customer_name") or "", "company": it.get("customer_company") or "",
            "email": it.get("customer_email") or "", "status": it.get("status_name") or "",
            "job": (it.get("project_info") or it.get("job_site_name") or "").strip(),
            "dnc": bool(it.get("do_not_contact")), "reminder": state,
            "sent_count": series.get("sent_count") if series else None, "max_count": series.get("max_count") if series else None,
            "next_due": series.get("next_due") if series else None, "last_answer": last}


def quote_status(req: Request, *, store=None, reminders=None, responses=None) -> Result:
    store, reminders, responses = _stores(store, reminders, responses)
    if req.quote_ref:
        it = store.get_inquiry(req.quote_ref)
        if it is None:
            return Result("not_found", "quote_status", {"what": "quote", "query": req.quote_ref})
        return Result("ok", "quote_status", _detail(it, reminders, responses))
    query = (req.text or "").strip()
    found = store.get_inquiries(q=query, limit=MAX_OPTIONS + 1, dnc="all")
    items, total = found.get("items") or [], int(found.get("total") or 0)
    if total == 0:
        return Result("not_found", "quote_status", {"what": "quote", "query": query})
    if total == 1:
        return Result("ok", "quote_status", _detail(items[0], reminders, responses))
    return Result("ambiguous", "quote_status", {"what": "quote", "query": query, "total": total},
                  options=tuple(_option(it) for it in items[:MAX_OPTIONS]))


def quote_counts_for_week(week_start: date, store=None) -> dict:
    if store is None:
        from mirror.store import mirror_store
        store = mirror_store()
    lo, hi = week_start.isoformat(), (week_start + timedelta(days=6)).isoformat()
    by_status: dict[str, int] = {}
    total = 0
    for it in (store.get_inquiries(limit=0, dnc="all").get("items") or []):
        d = (it.get("inquiry_date") or "")[:10]
        if lo <= d <= hi:
            total += 1
            name = it.get("status_name") or "No status"
            by_status[name] = by_status.get(name, 0) + 1
    return {"total": total, "by_status": by_status}
```

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest test_assistant_lookups_quotes.py -q`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add access-hub/assistant/freshness.py access-hub/assistant/lookups_quotes.py access-hub/test_assistant_lookups_quotes.py
git commit -m "feat(assistant): quote status lookup and data freshness"
```

---

### Task 8: Answer templates

**Files:**
- Create: `access-hub/assistant/answer.py`
- Test: `access-hub/test_assistant_answer.py`

**Interfaces:**
- Consumes: `types.Result`, `Timesheet.hoursfmt.hours_text`, `dates.fmt`.
- Produces: `answer.render(res: Result) -> {"text": str, "source": str | None, "options": [{"label": str, "ask": str | None}]}`; constants `answer.UNKNOWN`, `answer.EXAMPLES` (list of 4 strings).

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_assistant_answer.py
from assistant import answer
from assistant.types import Result
from Timesheet.hoursfmt import hours_text


def day(**kw):
    d = {"span": "day", "employee": "Chris Allen", "day": "2026-10-30", "clock_in": "2026-10-30T07:02:00",
         "clock_out": "2026-10-30T15:35:00", "lunch_taken": True, "clocked": 8.03, "logged": 8.0, "paid": 8.0}
    d.update(kw)
    return Result("ok", "person_hours", d, as_of="7:05 PM, Mon 2 Nov")


def test_day_answer_has_every_number_from_the_data():
    out = answer.render(day())
    t = out["text"]
    assert "Chris Allen on Fri 30 Oct 2026" in t and "7:02 AM" in t and "3:35 PM" in t
    assert hours_text(8.03) in t and hours_text(8.0) in t
    assert "lunch deducted" in t
    assert out["source"] == "Source: Hub timesheet and clock records, as of 7:05 PM, Mon 2 Nov."


def test_day_without_a_record():
    t = answer.render(day(clock_in=None, clock_out=None, clocked=0, logged=0, paid=0))["text"]
    assert t == "Chris Allen has no clock record on Fri 30 Oct 2026."


def test_day_without_a_record_but_with_logged_hours():
    t = answer.render(day(clock_in=None, clock_out=None, clocked=0, logged=4.0, paid=0))["text"]
    assert t.startswith("Chris Allen has no clock record on Fri 30 Oct 2026.") and hours_text(4.0) in t


def test_open_punch():
    t = answer.render(day(clock_out=None, clocked=0, paid=0))["text"]
    assert "has not clocked out yet" in t


def test_week_answer():
    days = [{"date": f"2026-10-{25 + i}", "weekday": w, "logged": 0.0, "clocked": 0.0, "paid": 0.0}
            for i, w in enumerate(["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"])]
    days[5].update(logged=8.0, clocked=8.03, paid=8.0)
    res = Result("ok", "person_hours", {"span": "week", "employee": "Chris Allen", "week_start": "2026-10-25", "days": days,
                                        "logged_total": 8.0, "clocked_total": 8.03, "paid_total": 8.0})
    t = answer.render(res)["text"]
    assert "Chris Allen, the week Sun 25 Oct 2026 to Sat 31 Oct 2026" in t
    assert "Fri 30 Oct" in t and "Total" in t and hours_text(8.03) in t


def test_week_report_text_and_hidden_columns():
    res = Result("ok", "week_report", {
        "week_start": "2026-10-25",
        "rows": [{"employee": "Chris Allen", "logged": 8.0, "clocked": None, "paid": None, "time_off": None}],
        "totals": {"logged": 8.0, "clocked": None, "paid": None}, "quotes": None})
    t = answer.render(res)["text"]
    assert "Chris Allen: logged" in t and "clocked" not in t and "paid" not in t.lower() and "Quotes" not in t


def test_week_report_with_everything():
    res = Result("ok", "week_report", {
        "week_start": "2026-10-25",
        "rows": [{"employee": "Chris Allen", "logged": 8.0, "clocked": 8.03, "paid": 8.0, "time_off": 0.0}],
        "totals": {"logged": 8.0, "clocked": 8.03, "paid": 8.0}, "quotes": {"total": 3, "by_status": {"Approved": 1, "Pending": 2}}})
    t = answer.render(res)["text"]
    assert "paid" in t and "time off" in t and "Quotes dated that week: 3" in t and "Pending 2" in t


def test_empty_week_report():
    res = Result("ok", "week_report", {"week_start": "2026-06-07", "rows": [], "totals": {"logged": 0, "clocked": 0, "paid": 0},
                                        "quotes": None})
    assert "No hours were logged or clocked" in answer.render(res)["text"]


QUOTE = {"number": "2044-26-44", "id": 1570, "date": "2026-10-12", "customer": "Jo Smith", "company": "Acme Doors",
         "email": "jo@acme.com", "status": "Pending", "job": "Lobby doors", "dnc": False, "reminder": "on", "sent_count": 2,
         "max_count": 5, "next_due": "2026-11-12 09:00:00", "last_answer": None}


def test_quote_answer():
    out = answer.render(Result("ok", "quote_status", dict(QUOTE), as_of="7:05 PM, Mon 2 Nov"))
    t = out["text"]
    assert "Quote 2044-26-44" in t and "Jo Smith" in t and "Acme Doors" in t and "Pending" in t and "12 Oct 2026" in t
    assert "2 of 5 sent" in t and "12 Nov 2026" in t and "hasn't answered yet" in t
    assert out["source"] == "Source: Hub quote records, as of 7:05 PM, Mon 2 Nov."


def test_quote_do_not_contact_and_last_answer():
    q = dict(QUOTE, dnc=True, last_answer={"label": "Remind me in 1 week", "at": "2026-10-20 10:00:00", "note": ""})
    t = answer.render(Result("ok", "quote_status", q))["text"]
    assert "Do Not Contact" in t and "Remind me in 1 week" in t and "20 Oct 2026" in t


def test_quote_reminders_off_and_paused():
    assert "Follow-up reminders: off" in answer.render(Result("ok", "quote_status", dict(QUOTE, reminder="off", sent_count=None)))["text"]
    assert "paused" in answer.render(Result("ok", "quote_status", dict(QUOTE, reminder="paused")))["text"]


def test_not_found_texts():
    assert answer.render(Result("not_found", "quote_status", {"what": "quote", "query": "Acme"}))["text"] == \
        "I couldn't find a quote for 'Acme'. Try the quote number or the customer's e-mail."
    assert answer.render(Result("not_found", "person_hours", {"what": "worker", "query": "Chrs"}))["text"] == \
        "I couldn't find a worker called 'Chrs'."


def test_ambiguous_worker_and_quote():
    w = answer.render(Result("ambiguous", "person_hours", {"what": "worker", "query": "chris"}, options=("Chris Allen", "Chris Bell")))
    assert w["text"].startswith("Which one?") and "Chris Allen" in w["text"] and w["options"][0] == {"label": "Chris Allen", "ask": None}
    q = answer.render(Result("ambiguous", "quote_status", {"what": "quote", "query": "acme", "total": 2},
                             options=({"number": "2053-26-50", "date": "2026-10-28", "job": "Warehouse doors", "status": "Approved"},
                                      {"number": "2044-26-44", "date": "2026-10-12", "job": "Lobby doors", "status": "Pending"})))
    assert "2 quotes match 'acme'" in q["text"] and "2053-26-50" in q["text"]
    assert q["options"][0]["ask"] == "quote 2053-26-50"


def test_examples_and_unknown():
    assert len(answer.EXAMPLES) == 4 and answer.UNKNOWN.startswith("I can't answer that yet.")
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_answer.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.answer`).

- [ ] **Step 3: Implement**

```python
# access-hub/assistant/answer.py
"""
Templates: a lookup Result -> the reply text. Every number is copied from the lookup data and formatted with the timesheet's own
hours formatter, so the model never has a chance to misstate one.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from Timesheet.hoursfmt import hours_text

from .dates import fmt
from .types import Result

EXAMPLES = ["What is the status of quote 1570?", "What were Chris's clock hours last Friday?",
            "How many hours did I work this week?", "Report for this week"]
UNKNOWN = "I can't answer that yet. You can ask, for example: " + "; ".join('"' + e + '"' for e in EXAMPLES) + "."


def _h(v) -> str:
    return hours_text(v or 0.0)


def _time(iso) -> str:
    try:
        return f"{datetime.fromisoformat(iso):%I:%M %p}".lstrip("0")
    except (TypeError, ValueError):
        return "?"


def _date(text) -> str:
    try:
        return fmt(date.fromisoformat(str(text)[:10]))
    except ValueError:
        return str(text or "")


def _source(what: str, as_of: Optional[str]) -> str:
    return f"Source: {what}" + (f", as of {as_of}" if as_of else "") + "."


def _day(d: dict) -> str:
    name, when = d["employee"], _date(d["day"])
    if not d["clock_in"]:
        text = f"{name} has no clock record on {when}."
        if d["logged"]:
            text += f" Logged on jobs: {_h(d['logged'])} h."
        return text
    text = f"{name} on {when}: clocked in {_time(d['clock_in'])}"
    if d["clock_out"]:
        text += f", out {_time(d['clock_out'])} ({_h(d['clocked'])} h clocked, {'lunch deducted' if d['lunch_taken'] else 'no lunch'})."
    else:
        text += " and has not clocked out yet."
    return text + f" Logged on jobs: {_h(d['logged'])} h. Paid hours: {_h(d['paid'])} h."


def _week(d: dict) -> str:
    start = date.fromisoformat(d["week_start"])
    lines = [f"{d['employee']}, the week {fmt(start)} to {fmt(date.fromisoformat(d['days'][6]['date']))}:"]
    for x in d["days"]:
        if x["logged"] or x["clocked"] or x["paid"]:
            short = _date(x["date"])[4:-5]                                   # 'Fri 30 Oct 2026' -> '30 Oct'
            lines.append(f"{x['weekday']} {short}: logged {_h(x['logged'])}, clocked {_h(x['clocked'])}, paid {_h(x['paid'])}")
    lines.append(f"Total: logged {_h(d['logged_total'])} h, clocked {_h(d['clocked_total'])} h, paid {_h(d['paid_total'])} h.")
    return "\n".join(lines)


def _report(d: dict) -> str:
    start = date.fromisoformat(d["week_start"])
    lines = [f"Week report: {fmt(start)} to {fmt(start + timedelta(days=6))}"]
    if not d["rows"]:
        lines.append("No hours were logged or clocked that week.")
    for r in d["rows"]:
        parts = [f"logged {_h(r['logged'])} h"]
        if r["clocked"] is not None:
            parts += [f"clocked {_h(r['clocked'])} h", f"paid {_h(r['paid'])} h"]
        if r["time_off"] is not None:
            parts.append(f"time off {_h(r['time_off'])} h")
        lines.append(f"{r['employee']}: " + ", ".join(parts))
    t = d["totals"]
    if d["rows"]:
        parts = [f"logged {_h(t['logged'])} h"]
        if t["clocked"] is not None:
            parts += [f"clocked {_h(t['clocked'])} h", f"paid {_h(t['paid'])} h"]
        lines.append("Totals: " + ", ".join(parts))
    q = d.get("quotes")
    if q is not None:
        by = ", ".join(f"{k} {v}" for k, v in sorted(q["by_status"].items())) or "none"
        lines.append(f"Quotes dated that week: {q['total']} ({by})")
    return "\n".join(lines)


def _quote(d: dict) -> str:
    who = d["customer"] + (f" ({d['company']})" if d["company"] else "")
    lines = [f"Quote {d['number']} - {who}" + (f" - {d['job']}" if d["job"] else ""),
             f"Status: {d['status'] or 'none set'}. Quote date: {_date(d['date'])}."]
    if d["dnc"]:
        lines.append("This customer is on the Do Not Contact list; no reminders are sent.")
    elif d["reminder"] == "on":
        due = f", next due {_date(d['next_due'])}" if d.get("next_due") else ""
        lines.append(f"Follow-up reminders: on ({d['sent_count']} of {d['max_count']} sent{due}).")
    elif d["reminder"] == "paused":
        lines.append("Follow-up reminders: paused.")
    else:
        lines.append("Follow-up reminders: off.")
    la = d.get("last_answer")
    if la:
        lines.append(f"Customer's last answer: \"{la['label']}\" on {_date(la['at'])}." + (f" Note: {la['note']}" if la["note"] else ""))
    else:
        lines.append("The customer hasn't answered yet.")
    return "\n".join(lines)


def render(res: Result) -> dict:
    if res.kind == "not_found":
        what, query = res.data.get("what"), res.data.get("query")
        if what == "quote":
            text = f"I couldn't find a quote for '{query}'. Try the quote number or the customer's e-mail."
        else:
            text = f"I couldn't find a worker called '{query}'."
        return {"text": text, "source": None, "options": []}
    if res.kind == "ambiguous":
        if res.data.get("what") == "quote":
            lines = [f"{res.data['total']} quotes match '{res.data['query']}'. The newest are:"]
            lines += [f"{o['number']} ({_date(o['date'])}, {o['job'] or 'no job text'}, {o['status'] or 'no status'})" for o in res.options]
            lines.append("Ask again with the quote number.")
            return {"text": "\n".join(lines), "source": None,
                    "options": [{"label": o["number"], "ask": f"quote {o['number']}"} for o in res.options]}
        return {"text": "Which one? " + ", ".join(res.options) + ".", "source": None,
                "options": [{"label": n, "ask": None} for n in res.options]}
    if res.lookup == "quote_status":
        return {"text": _quote(res.data), "source": _source("Hub quote records", res.as_of), "options": []}
    if res.lookup == "week_report":
        return {"text": _report(res.data), "source": _source("Hub timesheet and clock records", res.as_of), "options": []}
    text = _day(res.data) if res.data.get("span") == "day" else _week(res.data)
    return {"text": text, "source": _source("Hub timesheet and clock records", res.as_of), "options": []}
```

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest test_assistant_answer.py -q`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add access-hub/assistant/answer.py access-hub/test_assistant_answer.py
git commit -m "feat(assistant): answer templates"
```

---

### Task 9: Audit log

**Files:**
- Create: `access-hub/assistant/audit.py`
- Test: `access-hub/test_assistant_audit.py`

**Interfaces:**
- Produces: `audit.DB_PATH` (module attribute, default `assistant.db` beside `timesheet.db`, overridable by env `ASSISTANT_DB_PATH`); `audit.record(asker_name, source, question, lookup, args: dict, answer, refused: bool, kind: str) -> int`; `audit.list_recent(limit=50) -> list[dict]` (newest first); `audit.flag(log_id: int, by: str) -> bool`; `audit.get(log_id) -> dict | None`; `audit.purge(days: int, today: date | None = None) -> int`; `audit.purge_once_a_day(days: int) -> None`; module attribute `audit._last_purge`.

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_assistant_audit.py
from datetime import datetime, timedelta

import pytest

from assistant import audit


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DB_PATH", str(tmp_path / "assistant.db"))
    monkeypatch.setattr(audit, "_last_purge", None)


def test_record_and_list():
    i = audit.record("Chris Allen", "worker", "my hours", "my_hours", {"date_phrase": "today"}, "answer text", False, "ok")
    rows = audit.list_recent()
    assert rows[0]["id"] == i and rows[0]["asker"] == "Chris Allen" and rows[0]["question"] == "my hours"
    assert rows[0]["args"] == {"date_phrase": "today"} and rows[0]["refused"] is False and rows[0]["flagged"] is False


def test_newest_first_and_limit():
    for n in range(5):
        audit.record("a", "worker", f"q{n}", "x", {}, "", False, "ok")
    rows = audit.list_recent(3)
    assert [r["question"] for r in rows] == ["q4", "q3", "q2"]


def test_flag():
    i = audit.record("a", "worker", "q", "x", {}, "", False, "ok")
    assert audit.flag(i, "a") is True
    row = audit.get(i)
    assert row["flagged"] is True and row["flagged_by"] == "a"
    assert audit.flag(9999, "a") is False


def test_refused_is_stored():
    audit.record("a", "worker", "q", "quote_status", {}, "Quote questions are available to office staff.", True, "refused")
    assert audit.list_recent()[0]["refused"] is True


def test_purge_removes_old_rows_only():
    old = audit.record("a", "worker", "old", "x", {}, "", False, "ok")
    audit.record("a", "worker", "new", "x", {}, "", False, "ok")
    conn = audit._connect()
    with conn:
        conn.execute("UPDATE assistant_log SET asked_at = ? WHERE id = ?", ((datetime.now() - timedelta(days=100)).isoformat(timespec="seconds"), old))
    conn.close()
    assert audit.purge(90) == 1
    assert [r["question"] for r in audit.list_recent()] == ["new"]


def test_questions_are_truncated():
    i = audit.record("a", "worker", "q" * 2000, "x", {}, "a" * 5000, False, "ok")
    row = audit.get(i)
    assert len(row["question"]) == 500 and len(row["answer"]) == 2000
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_audit.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.audit`).

- [ ] **Step 3: Implement**

```python
# access-hub/assistant/audit.py
"""
The assistant's log: every question, the lookup it ran, who asked and what was answered. Kept in its own file (assistant.db, next to
timesheet.db) so it can never cause a write lock on the data people are working in. Old rows are purged after `assistant_log_days`.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from Timesheet import db as tdb

DB_PATH = os.getenv("ASSISTANT_DB_PATH") or str(Path(tdb.DB_PATH).with_name("assistant.db"))
_lock = threading.Lock()
_last_purge: Optional[date] = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS assistant_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asked_at TEXT NOT NULL,
    asker TEXT NOT NULL,
    source TEXT NOT NULL,
    question TEXT NOT NULL,
    lookup TEXT NOT NULL DEFAULT '',
    args TEXT NOT NULL DEFAULT '{}',
    answer TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    refused INTEGER NOT NULL DEFAULT 0,
    flagged INTEGER NOT NULL DEFAULT 0,
    flagged_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_assistant_log_when ON assistant_log (asked_at);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def _row(r) -> dict:
    d = dict(r)
    d["args"] = json.loads(d["args"] or "{}")
    d["refused"], d["flagged"] = bool(d["refused"]), bool(d["flagged"])
    return d


def record(asker: str, source: str, question: str, lookup: str, args: dict, answer: str, refused: bool, kind: str) -> int:
    with _lock:
        conn = _connect()
        try:
            with conn:
                cur = conn.execute(
                    "INSERT INTO assistant_log (asked_at, asker, source, question, lookup, args, answer, kind, refused) VALUES (?,?,?,?,?,?,?,?,?)",
                    (datetime.now().isoformat(timespec="seconds"), asker, source, question[:500], lookup,
                     json.dumps(args or {}), (answer or "")[:2000], kind, 1 if refused else 0))
            return int(cur.lastrowid)
        finally:
            conn.close()


def list_recent(limit: int = 50) -> list[dict]:
    conn = _connect()
    try:
        return [_row(r) for r in conn.execute("SELECT * FROM assistant_log ORDER BY id DESC LIMIT ?", (max(1, min(500, int(limit))),))]
    finally:
        conn.close()


def get(log_id: int) -> Optional[dict]:
    conn = _connect()
    try:
        r = conn.execute("SELECT * FROM assistant_log WHERE id = ?", (int(log_id),)).fetchone()
        return _row(r) if r else None
    finally:
        conn.close()


def flag(log_id: int, by: str) -> bool:
    with _lock:
        conn = _connect()
        try:
            with conn:
                cur = conn.execute("UPDATE assistant_log SET flagged = 1, flagged_by = ? WHERE id = ?", (by, int(log_id)))
            return cur.rowcount > 0
        finally:
            conn.close()


def purge(days: int, today: Optional[date] = None) -> int:
    cutoff = datetime.combine(today or date.today(), datetime.min.time()) - timedelta(days=max(1, int(days)))
    with _lock:
        conn = _connect()
        try:
            with conn:
                cur = conn.execute("DELETE FROM assistant_log WHERE asked_at < ?", (cutoff.isoformat(timespec="seconds"),))
            return cur.rowcount
        finally:
            conn.close()


def purge_once_a_day(days: int) -> None:
    """Called after a question is logged; purges at most once per calendar day."""
    global _last_purge
    today = date.today()
    if _last_purge != today:
        _last_purge = today
        purge(days, today)
```

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest test_assistant_audit.py -q`
Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add access-hub/assistant/audit.py access-hub/test_assistant_audit.py
git commit -m "feat(assistant): audit log in its own database file"
```

---

### Task 10: Local model client and scoring script

**Files:**
- Create: `access-hub/assistant/model_client.py`, `access-hub/tools/score_assistant_model.py`
- Test: `access-hub/test_assistant_model_client.py`

**Interfaces:**
- Consumes: `httpx` (module-level `httpx.post`), `interpret.validate`, `question_set.QUESTIONS`.
- Produces: `model_client.parse(question: str) -> dict | None` (None on any failure: runner down, timeout, busy, non-JSON, non-object); module settings `URL`, `MODEL`, `TIMEOUT`, `THREADS`, `GATE_WAIT` read from env `ASSISTANT_MODEL_URL` (default `http://127.0.0.1:11434`), `ASSISTANT_MODEL` (default `qwen2.5:7b`), `ASSISTANT_MODEL_TIMEOUT` (default `20`), `ASSISTANT_MODEL_THREADS` (default `4`).

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_assistant_model_client.py
import json
import threading

import httpx
import pytest

from assistant import model_client


class FakeResponse:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("bad", request=None, response=None)

    def json(self):
        return self._body


def fake_post(response=None, exc=None, seen=None):
    def post(url, json=None, timeout=None):
        if seen is not None:
            seen.update({"url": url, "json": json, "timeout": timeout})
        if exc:
            raise exc
        return response
    return post


def test_good_reply_is_parsed_and_the_call_is_bounded(monkeypatch):
    seen = {}
    reply = {"lookup": "clock_hours", "person": "Chris", "date_phrase": "last friday"}
    monkeypatch.setattr(model_client.httpx, "post", fake_post(FakeResponse({"response": json.dumps(reply)}), seen=seen))
    assert model_client.parse("chris hours fri") == reply
    assert seen["url"] == "http://127.0.0.1:11434/api/generate"
    assert seen["timeout"] == 20.0
    body = seen["json"]
    assert body["stream"] is False and body["format"] == "json" and body["keep_alive"] == "5m"
    assert body["options"]["temperature"] == 0 and body["options"]["num_thread"] == 4
    assert "chris hours fri" in body["prompt"]


@pytest.mark.parametrize("response", [FakeResponse({"response": "not json"}), FakeResponse({"response": "[1,2]"}),
                                       FakeResponse({"nothing": 1}), FakeResponse({}, status=500)])
def test_bad_replies_are_none(monkeypatch, response):
    monkeypatch.setattr(model_client.httpx, "post", fake_post(response))
    assert model_client.parse("x") is None


@pytest.mark.parametrize("exc", [httpx.ConnectError("down"), httpx.ReadTimeout("slow")])
def test_runner_down_or_slow_is_none(monkeypatch, exc):
    monkeypatch.setattr(model_client.httpx, "post", fake_post(exc=exc))
    assert model_client.parse("x") is None


def test_only_one_run_at_a_time(monkeypatch):
    started, release = threading.Event(), threading.Event()

    def slow_post(url, json=None, timeout=None):
        started.set()
        release.wait(5)
        return FakeResponse({"response": "{}"})

    monkeypatch.setattr(model_client.httpx, "post", slow_post)
    monkeypatch.setattr(model_client, "GATE_WAIT", 0.05)
    t = threading.Thread(target=model_client.parse, args=("first",))
    t.start()
    assert started.wait(2)
    assert model_client.parse("second") is None          # the gate is held: busy means "not understood", never a pile-up
    release.set()
    t.join(5)


def test_a_long_question_is_cut(monkeypatch):
    seen = {}
    monkeypatch.setattr(model_client.httpx, "post", fake_post(FakeResponse({"response": "{}"}), seen=seen))
    model_client.parse("q" * 5000)
    prompt = seen["json"]["prompt"]
    assert "q" * 300 in prompt and "q" * 301 not in prompt
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_model_client.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.model_client`).

- [ ] **Step 3: Implement**

```python
# access-hub/assistant/model_client.py
"""
The optional local model (Ollama on this PC). It only turns a question into a small JSON request; code does everything else.
One run at a time, a hard timeout, a CPU thread cap and unloading after idle keep it from slowing the Hub. Any failure is None.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Optional

import httpx

log = logging.getLogger("hub.assistant")

URL = os.getenv("ASSISTANT_MODEL_URL", "http://127.0.0.1:11434")
MODEL = os.getenv("ASSISTANT_MODEL", "qwen2.5:7b")
TIMEOUT = float(os.getenv("ASSISTANT_MODEL_TIMEOUT", "20"))
THREADS = int(os.getenv("ASSISTANT_MODEL_THREADS", "4"))
GATE_WAIT = 2.0
_gate = threading.Semaphore(1)

PROMPT = (
    "You turn a question into a JSON request. Reply with ONE line of JSON and nothing else.\n"
    "Lookups: quote_status (fields quote_ref or text), clock_hours (person, date_phrase), my_hours (date_phrase), "
    "week_report (date_phrase).\n"
    "Use null for a field that is not in the question. date_phrase keeps the user's own words, for example \"last friday\". "
    "Do not answer the question.\n"
    "Question: {question}\nJSON:"
)


def parse(question: str) -> Optional[dict]:
    if not _gate.acquire(timeout=GATE_WAIT):
        return None
    try:
        r = httpx.post(f"{URL}/api/generate", json={
            "model": MODEL, "prompt": PROMPT.format(question=question[:300]), "format": "json", "stream": False,
            "keep_alive": "5m", "options": {"temperature": 0, "num_thread": THREADS, "num_predict": 120}}, timeout=TIMEOUT)
        r.raise_for_status()
        out = json.loads(r.json().get("response", ""))
        return out if isinstance(out, dict) else None
    except Exception as e:  # noqa: BLE001 - runner down, slow or confused: the question is simply not understood
        log.warning("assistant model unavailable: %s", e)
        return None
    finally:
        _gate.release()
```

```python
# access-hub/tools/score_assistant_model.py
"""
Scores a real local model on the shared question set: how many questions it turns into the right request, and how fast.
Not part of the normal test run. Usage (from access-hub):  python tools/score_assistant_model.py [model-name]
"""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from assistant import interpret, model_client  # noqa: E402
from assistant.question_set import QUESTIONS  # noqa: E402


def main() -> int:
    if len(sys.argv) > 1:
        model_client.MODEL = sys.argv[1]
    right = total = 0
    times = []
    for question, lookup, fields in QUESTIONS:
        if lookup is None or not question:
            continue
        total += 1
        t = time.perf_counter()
        req = interpret.validate(model_client.parse(question))
        times.append(time.perf_counter() - t)
        ok = req is not None and req.lookup == lookup and all(
            (getattr(req, k) or "").lower() == v.lower() for k, v in fields.items() if k != "date_phrase" or v)
        right += ok
        print(("OK   " if ok else "MISS ") + question + ("" if ok else f"   -> {req}"))
    times.sort()
    print(f"\nmodel {model_client.MODEL}: {right}/{total} right, median {times[len(times) // 2]:.1f}s, slowest {times[-1]:.1f}s")
    return 0 if right else 1


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest test_assistant_model_client.py -q`
Expected: 9 passed.

- [ ] **Step 5: Commit**

```bash
git add access-hub/assistant/model_client.py access-hub/tools/score_assistant_model.py access-hub/test_assistant_model_client.py
git commit -m "feat(assistant): local model client and scoring script"
```

---

### Task 11: The engine

**Files:**
- Create: `access-hub/assistant/engine.py`
- Test: `access-hub/test_assistant_engine.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `engine.ask(question: str, asker: Asker, *, today: date | None = None, model_parse=None, conn=None, store=None, reminders=None, responses=None) -> dict` returning `{"id": int, "kind": "ok"|"not_found"|"ambiguous"|"refused"|"need"|"unknown"|"error", "lookup": str, "answer": str, "source": str | None, "options": list}`. It writes one audit row per call. The modules `engine.lookups_time` and `engine.lookups_quotes` are referenced as attributes so tests can monkeypatch them.

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_assistant_engine.py
from datetime import date

import pytest

from Timesheet import access as ts_access, db as tdb
from assistant import audit, engine
from assistant.types import Asker
from test_assistant_lookups_quotes import FakeReminders, FakeResponses, FakeStore, Q1570, Q2353
from test_assistant_seed import add_entry, add_punch, seed_people

TODAY = date(2026, 11, 2)
FRI = date(2026, 10, 30)
OWNER = Asker("Hub owner", "admin", "dashboard")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DB_PATH", str(tmp_path / "assistant.db"))
    monkeypatch.setattr(audit, "_last_purge", date.today())
    monkeypatch.setattr(ts_access, "role_defaults", lambda conn, role: {
        (r, p): v for r, perms in ts_access._DEFAULTS[ts_access.role_name(role)].items() for p, v in perms.items()})
    monkeypatch.setattr(ts_access, "overrides_for", lambda conn, employee: {})


@pytest.fixture()
def conn():
    tdb.init_db()
    c = tdb.get_connection()
    seed_people(c)
    add_punch(c, "Chris Allen", FRI)
    add_entry(c, "Chris Allen", FRI, 8.0)
    yield c
    c.close()


def ask(q, asker, conn, **kw):
    return engine.ask(q, asker, today=TODAY, conn=conn, store=FakeStore([Q1570, Q2353]), reminders=FakeReminders(),
                      responses=FakeResponses([]), **kw)


def worker(role, name):
    return Asker(name, role, "worker")


def test_supervisor_gets_a_clock_answer(conn):
    out = ask("What were Chris Allen's clock hours last Friday?", worker("supervisor", "Maria Lopez"), conn)
    assert out["kind"] == "ok" and "Chris Allen on Fri 30 Oct 2026" in out["answer"] and out["source"].startswith("Source:")
    assert audit.get(out["id"])["lookup"] == "clock_hours"


def test_worker_asking_for_someone_else_is_refused_and_no_data_is_read(conn, monkeypatch):
    calls = []
    monkeypatch.setattr(engine.lookups_time, "person_hours", lambda *a, **k: calls.append(a))
    out = ask("What were Chris Allen's clock hours last Friday?", worker("employee", "Pat Smith"), conn)
    assert out["kind"] == "refused" and out["answer"] == "You don't have access to other people's clock records."
    assert calls == []
    assert audit.get(out["id"])["refused"] is True


def test_refusal_does_not_reveal_whether_the_name_exists(conn):
    a = ask("hours of Chris Allen last friday", worker("employee", "Pat Smith"), conn)["answer"]
    b = ask("hours of Nobody Real last friday", worker("employee", "Pat Smith"), conn)["answer"]
    assert a == b == "You don't have access to other people's clock records."


def test_worker_can_ask_about_themselves(conn):
    out = ask("what were my clock hours last friday", worker("employee", "Chris Allen"), conn)
    assert out["kind"] == "ok" and "Chris Allen on Fri 30 Oct 2026" in out["answer"]


def test_a_worker_naming_themselves_works(conn):
    out = ask("chris allen's hours last friday", worker("employee", "Chris Allen"), conn)
    assert out["kind"] == "ok"


def test_ambiguous_first_name_asks_which_one(conn):
    out = ask("chris's hours last friday", OWNER, conn)
    assert out["kind"] == "ambiguous" and "Chris Allen" in out["answer"] and "Chris Bell" in out["answer"]


def test_unknown_worker_for_a_privileged_asker(conn):
    out = ask("zed's hours last friday", OWNER, conn)
    assert out["kind"] == "not_found" and "zed" in out["answer"].lower()


def test_quote_refused_for_a_worker_allowed_for_sales_and_owner(conn):
    assert ask("status of quote 1570", worker("employee", "Pat Smith"), conn)["answer"] == "Quote questions are available to office staff."
    for asker in (worker("sales", "Pat Smith"), OWNER):
        out = ask("status of quote 1570", asker, conn)
        assert out["kind"] == "ok" and "Quote 2044-26-44" in out["answer"]


def test_quote_ambiguity_gives_clickable_options(conn):
    out = ask("quote for acme", OWNER, conn)
    assert out["kind"] == "ambiguous" and out["options"][0]["ask"] == "quote 2053-26-50"


def test_my_hours_for_the_owner_asks_for_a_name(conn):
    out = ask("how many hours did I work this week", OWNER, conn)
    assert out["kind"] == "need" and "by name" in out["answer"]


def test_my_hours_week(conn):
    out = ask("how many hours did I work last week", worker("employee", "Chris Allen"), conn)
    assert out["kind"] == "ok" and "Total:" in out["answer"]


def test_week_report_for_supervisor_not_for_employee(conn):
    assert ask("report for last week", worker("supervisor", "Maria Lopez"), conn)["kind"] == "ok"
    out = ask("report for last week", worker("employee", "Pat Smith"), conn)
    assert out["kind"] == "refused" and out["answer"].startswith("The weekly report is available")


def test_week_report_includes_quotes_only_for_those_allowed(conn, monkeypatch):
    monkeypatch.setattr(engine.lookups_quotes, "quote_counts_for_week",
                        lambda week, store=None: {"total": 2, "by_status": {"Approved": 1, "Pending": 1}})
    assert "Quotes dated that week" in ask("report for last week", OWNER, conn)["answer"]
    assert "Quotes dated that week" not in ask("report for last week", worker("supervisor", "Maria Lopez"), conn)["answer"]


def test_future_dates_get_a_question_back(conn):
    out = ask("chris allen's hours this friday", OWNER, conn)
    assert out["kind"] == "need" and "hasn't happened yet" in out["answer"]


def test_a_date_is_echoed_back(conn):
    out = ask("chris allen's hours today", OWNER, conn)
    assert "Mon 2 Nov 2026" in out["answer"]


def test_not_understood(conn):
    out = ask("what is the weather", OWNER, conn)
    assert out["kind"] == "unknown" and out["answer"].startswith("I can't answer that yet.")


def test_the_model_is_asked_only_when_the_matcher_fails(conn):
    seen = []

    def model(q):
        seen.append(q)
        return {"lookup": "quote_status", "text": "zed"}

    ask("status of quote 1570", OWNER, conn, model_parse=model)
    assert seen == []
    ask("any news about the zed people", OWNER, conn, model_parse=model)
    assert seen == ["any news about the zed people"]


def test_a_crash_in_a_lookup_becomes_a_calm_error(conn, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db gone")
    monkeypatch.setattr(engine.lookups_time, "person_hours", boom)
    out = ask("chris allen's hours last friday", OWNER, conn)
    assert out["kind"] == "error" and "went wrong" in out["answer"] and "db gone" not in out["answer"]
    assert audit.get(out["id"])["kind"] == "error"


def test_as_of_comes_from_the_mirror(conn):
    out = ask("status of quote 1570", OWNER, conn)
    assert "as of" in out["source"]


def test_empty_and_overlong_questions(conn):
    assert ask("   ", OWNER, conn)["kind"] == "unknown"
    assert ask("x" * 1000, OWNER, conn)["kind"] == "unknown"
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_engine.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.engine`).

- [ ] **Step 3: Implement**

```python
# access-hub/assistant/engine.py
"""
The whole flow for one question: interpret -> resolve -> guard -> lookup -> answer -> log. Permission is decided before any data is
read, and a worker who may not see other people's records gets the same refusal whether or not the name they typed exists.
"""
from __future__ import annotations

import dataclasses
import logging
from datetime import date
from typing import Optional

from Timesheet import db as tdb, weeks

from . import answer, audit, dates, freshness, guard, interpret, lookups_quotes, lookups_time, resolve, settings
from .types import Asker, Request, Result

log = logging.getLogger("hub.assistant")

MAX_QUESTION = 300
ERROR_TEXT = "Something went wrong while looking that up. Please try again, or ask an admin."
NEED_NAME = "Ask for a person by name, for example \"Chris's hours last Friday\"."


def _out(kind: str, lookup: str, text: str, source=None, options=None, args=None) -> dict:
    return {"kind": kind, "lookup": lookup, "answer": text, "source": source, "options": options or [], "args": args or {}}


def _from_result(res: Result, args: dict) -> dict:
    r = answer.render(res)
    return _out(res.kind, res.lookup, r["text"], r["source"], r["options"], args)


def _run(question: str, asker: Asker, today: date, model_parse, conn, store, reminders, responses) -> dict:
    if not question or len(question) > MAX_QUESTION:
        return _out("unknown", "", answer.UNKNOWN)
    req: Optional[Request] = interpret.interpret(question, model_parse)
    if req is None:
        return _out("unknown", "", answer.UNKNOWN)
    args = {k: v for k, v in dataclasses.asdict(req).items() if v and k != "lookup"}
    as_of = freshness.refreshed_at(store)

    if req.lookup == "quote_status":
        refusal = guard.check(conn, asker, "quote_status")
        if refusal:
            return _out("refused", req.lookup, refusal, args=args)
        res = lookups_quotes.quote_status(req, store=store, reminders=reminders, responses=responses)
        return _from_result(dataclasses.replace(res, as_of=as_of), args)

    try:
        spec = dates.parse(req.date_phrase or ("this week" if req.lookup == "week_report" else "today"), today)
    except dates.DateError as e:
        return _out("need", req.lookup, str(e), args=args)
    week = weeks.week_start(spec.start)

    if req.lookup == "week_report":
        refusal = guard.check(conn, asker, "week_report", week=week, today=today)
        if refusal:
            return _out("refused", req.lookup, refusal, args=args)
        sections = guard.report_sections(conn, asker, week, today)
        counts = lookups_quotes.quote_counts_for_week(week, store=store) if sections["quotes"] else None
        res = lookups_time.week_report(conn, week, sections, counts)
        return _from_result(dataclasses.replace(res, as_of=as_of), args)

    if req.lookup == "my_hours":
        if asker.source != "worker":
            return _out("need", req.lookup, NEED_NAME, args=args)
        employee = asker.name
    else:                                                                       # clock_hours
        others_ok = guard.allowed_others(conn, asker, week, today)
        candidates = resolve.people(conn, req.person or "")
        if not others_ok:
            candidates = [c for c in candidates if c.strip().lower() == asker.name.strip().lower()]
            if not candidates:                                                   # same answer for a real and an invented name
                return _out("refused", req.lookup, guard.REFUSE_OTHERS_CLOCK, args=args)
        if not candidates:
            return _from_result(Result("not_found", "person_hours", {"what": "worker", "query": req.person}), args)
        if len(candidates) > 1:
            return _from_result(Result("ambiguous", "person_hours", {"what": "worker", "query": req.person}, options=tuple(candidates)), args)
        employee = candidates[0]

    refusal = guard.check(conn, asker, req.lookup, employee=employee, week=week, today=today)
    if refusal:
        return _out("refused", req.lookup, refusal, args=args)
    res = lookups_time.person_hours(conn, employee, spec)
    return _from_result(dataclasses.replace(res, as_of=as_of), args)


def ask(question: str, asker: Asker, *, today: Optional[date] = None, model_parse=None, conn=None, store=None,
        reminders=None, responses=None) -> dict:
    today = today or date.today()
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        try:
            out = _run((question or "").strip(), asker, today, model_parse, conn, store, reminders, responses)
        except Exception:  # noqa: BLE001 - the asker gets a calm message; the log has the details
            log.exception("assistant failed on a question")
            out = _out("error", "", ERROR_TEXT)
    finally:
        if own:
            conn.close()
    args = out.pop("args", {})
    try:
        out["id"] = audit.record(asker.name, asker.source, (question or "").strip(), out["lookup"], args, out["answer"],
                                 out["kind"] == "refused", out["kind"])
        audit.purge_once_a_day(settings.log_days())
    except Exception:  # noqa: BLE001 - a full disk or locked log must not stop the answer
        log.exception("assistant could not write its log")
        out["id"] = 0
    return out
```

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest test_assistant_engine.py -q`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add access-hub/assistant/engine.py access-hub/test_assistant_engine.py
git commit -m "feat(assistant): engine tying interpret, guard, lookups and log together"
```

---

### Task 12: Router and guarded registration

**Files:**
- Create: `access-hub/assistant/routes.py`
- Modify: `access-hub/main.py` (after `app.include_router(quote_response_router)`, around line 271)
- Test: `access-hub/test_assistant_routes.py`

**Interfaces:**
- Produces (all under `/api/assistant`):
  - `GET /status` -> `{"enabled": bool, "signed_in": bool, "can_configure": bool, "examples": [str], "model_enabled": bool}` (always 200; signed-out -> `enabled: false`).
  - `POST /ask` body `{"question": str (1..300)}` -> `{id, kind, lookup, answer, source, options}`; 404 when disabled, 401 when not signed in, 429 when rate-limited or busy.
  - `GET /log?limit=50` -> `{"rows": [...]}` (owner or worker Admin only, else 403).
  - `POST /log/{id}/flag` -> `{"ok": true}` (the asker who got the answer, or an admin; 404 for an unknown id).
  - `GET /settings`, `PUT /settings` body `{enabled?, model_enabled?, log_days? (1..365)}` (owner or worker Admin only).
- Module knobs: `routes.RATE_LIMIT_PER_MIN = 20`, `routes.MAX_CONCURRENT = 4`, `routes._recent` (per-user timestamps).

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_assistant_routes.py
import sys
from collections import defaultdict, deque

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import assistant
import config
import dashboard_auth
from Timesheet import access as ts_access, auth as ts_auth, db as tdb
from assistant import audit, routes, settings
from test_assistant_seed import seed_people


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DB_PATH", str(tmp_path / "assistant.db"))
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    monkeypatch.setattr(ts_access, "role_defaults", lambda conn, role: {
        (r, p): v for r, perms in ts_access._DEFAULTS[ts_access.role_name(role)].items() for p, v in perms.items()})
    monkeypatch.setattr(ts_access, "overrides_for", lambda conn, employee: {})
    monkeypatch.setattr(routes, "_recent", defaultdict(deque))
    tdb.init_db()
    c = tdb.get_connection()
    try:
        seed_people(c)
    finally:
        c.close()
    settings.update(enabled=True, model_enabled=False, log_days=90)
    yield
    settings.update(enabled=False, model_enabled=False, log_days=90)


@pytest.fixture()
def client():
    app = FastAPI()
    assert assistant.register(app) is True
    return TestClient(app)


def bearer(name, role="employee"):
    return {"Authorization": "Bearer " + ts_auth.make_token(name, role)}


def owner(client):
    cookie, _ = dashboard_auth.make_cookie_value()
    client.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return client


def test_status_signed_out_and_signed_in(client):
    assert client.get("/api/assistant/status").json()["enabled"] is False
    s = client.get("/api/assistant/status", headers=bearer("Pat Smith")).json()
    assert s["enabled"] is True and s["signed_in"] is True and s["can_configure"] is False and len(s["examples"]) == 4


def test_status_when_off_lets_only_the_owner_configure(client):
    settings.update(enabled=False)
    assert client.get("/api/assistant/status", headers=bearer("Pat Smith")).json()["enabled"] is False
    s = owner(client).get("/api/assistant/status").json()
    assert s["enabled"] is False and s["can_configure"] is True


def test_ask_needs_sign_in_and_the_switch(client):
    assert client.post("/api/assistant/ask", json={"question": "my hours today"}).status_code == 401
    settings.update(enabled=False)
    assert client.post("/api/assistant/ask", json={"question": "my hours today"}, headers=bearer("Pat Smith")).status_code == 404


def test_ask_returns_an_answer_and_logs_it(client):
    r = client.post("/api/assistant/ask", json={"question": "how many hours did I work today"}, headers=bearer("Pat Smith"))
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"id", "kind", "lookup", "answer", "source", "options"} and body["id"] > 0
    assert audit.get(body["id"])["asker"] == "Pat Smith"


def test_ask_validates_the_body(client):
    assert client.post("/api/assistant/ask", json={"question": ""}, headers=bearer("Pat Smith")).status_code == 422
    assert client.post("/api/assistant/ask", json={"question": "x" * 301}, headers=bearer("Pat Smith")).status_code == 422


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(routes, "RATE_LIMIT_PER_MIN", 2)
    for _ in range(2):
        assert client.post("/api/assistant/ask", json={"question": "my hours today"}, headers=bearer("Pat Smith")).status_code == 200
    assert client.post("/api/assistant/ask", json={"question": "my hours today"}, headers=bearer("Pat Smith")).status_code == 429


def test_log_is_admin_only(client):
    client.post("/api/assistant/ask", json={"question": "my hours today"}, headers=bearer("Pat Smith"))
    assert client.get("/api/assistant/log", headers=bearer("Pat Smith")).status_code == 403
    assert client.get("/api/assistant/log", headers=bearer("Ann Admin", "admin")).json()["rows"][0]["question"] == "my hours today"
    assert len(owner(client).get("/api/assistant/log").json()["rows"]) == 1


def test_flag_only_your_own_answer_unless_admin(client):
    i = client.post("/api/assistant/ask", json={"question": "my hours today"}, headers=bearer("Pat Smith")).json()["id"]
    assert client.post(f"/api/assistant/log/{i}/flag", headers=bearer("Chris Allen")).status_code == 403
    assert client.post(f"/api/assistant/log/{i}/flag", headers=bearer("Pat Smith")).json() == {"ok": True}
    assert audit.get(i)["flagged"] is True
    assert client.post("/api/assistant/log/999/flag", headers=bearer("Ann Admin", "admin")).status_code == 404


def test_settings_endpoints(client):
    assert client.get("/api/assistant/settings", headers=bearer("Pat Smith")).status_code == 403
    r = client.put("/api/assistant/settings", json={"model_enabled": True, "log_days": 30}, headers=bearer("Ann Admin", "admin"))
    assert r.json() == {"enabled": True, "model_enabled": True, "log_days": 30}
    assert client.put("/api/assistant/settings", json={"log_days": 0}, headers=bearer("Ann Admin", "admin")).status_code == 422


def test_register_never_raises_when_the_package_is_broken(monkeypatch):
    monkeypatch.setitem(sys.modules, "assistant.routes", None)       # makes `from .routes import router` raise ImportError
    assert assistant.register(FastAPI()) is False


def test_the_real_app_has_the_routes():
    from main import app
    paths = {r.path for r in app.routes}
    assert "/api/assistant/ask" in paths and "/api/assistant/status" in paths
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_routes.py -q`
Expected: FAIL (`ModuleNotFoundError: assistant.routes`).

- [ ] **Step 3: Implement the router**

```python
# access-hub/assistant/routes.py
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from Timesheet import access as ts_access

from . import answer, audit, engine, identity, model_client, settings
from .types import Asker

router = APIRouter(prefix="/api/assistant", tags=["assistant"])

RATE_LIMIT_PER_MIN = 20
MAX_CONCURRENT = 4
_pool = threading.BoundedSemaphore(MAX_CONCURRENT)
_recent: dict = defaultdict(deque)
_lock = threading.Lock()


class AskBody(BaseModel):
    question: str = Field(min_length=1, max_length=300)


class SettingsBody(BaseModel):
    enabled: bool | None = None
    model_enabled: bool | None = None
    log_days: int | None = Field(default=None, ge=1, le=365)


def _is_admin(asker: Asker) -> bool:
    return asker.source == "dashboard" or ts_access.role_name(asker.role) == "Admin"


def _require(request: Request) -> Asker:
    asker = identity.identify(request)
    if asker is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return asker


def _require_admin(request: Request) -> Asker:
    asker = _require(request)
    if not _is_admin(asker):
        raise HTTPException(status_code=403, detail="Admin access only.")
    return asker


def _rate_ok(key: str) -> bool:
    now = time.monotonic()
    with _lock:
        q = _recent[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= RATE_LIMIT_PER_MIN:
            return False
        q.append(now)
        return True


@router.get("/status")
def status(request: Request):
    asker = identity.identify(request)
    if asker is None:
        return {"enabled": False, "signed_in": False, "can_configure": False, "examples": [], "model_enabled": False}
    return {"enabled": settings.enabled(), "signed_in": True, "can_configure": _is_admin(asker),
            "examples": answer.EXAMPLES, "model_enabled": settings.model_enabled()}


@router.post("/ask")
def ask(body: AskBody, request: Request):
    if not settings.enabled():
        raise HTTPException(status_code=404, detail="Not found.")
    asker = _require(request)
    if not _rate_ok(asker.name.lower()):
        raise HTTPException(status_code=429, detail="Too many questions. Please wait a moment.")
    if not _pool.acquire(timeout=3):
        raise HTTPException(status_code=429, detail="The assistant is busy. Please try again in a moment.")
    try:
        model = model_client.parse if settings.model_enabled() else None
        out = engine.ask(body.question, asker, model_parse=model)
    finally:
        _pool.release()
    return {k: out[k] for k in ("id", "kind", "lookup", "answer", "source", "options")}


@router.get("/log")
def log(request: Request, limit: int = 50):
    _require_admin(request)
    return {"rows": audit.list_recent(limit)}


@router.post("/log/{log_id}/flag")
def flag(log_id: int, request: Request):
    asker = _require(request)
    row = audit.get(log_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Not found.")
    if row["asker"] != asker.name and not _is_admin(asker):
        raise HTTPException(status_code=403, detail="That answer was not yours.")
    audit.flag(log_id, asker.name)
    return {"ok": True}


@router.get("/settings")
def get_settings(request: Request):
    _require_admin(request)
    return settings.snapshot()


@router.put("/settings")
def put_settings(body: SettingsBody, request: Request):
    _require_admin(request)
    return settings.update(enabled=body.enabled, model_enabled=body.model_enabled, log_days=body.log_days)
```

- [ ] **Step 4: Register in `main.py`**

Read `access-hub/main.py` around the `app.include_router(quote_response_router)` line first and reuse the logger the file already uses if there is one. Insert directly after that line:

```python
try:  # the assistant is optional: if it cannot load, the Hub starts without it
    import assistant as _assistant
    _assistant.register(app)
except Exception:  # noqa: BLE001
    import logging as _logging
    _logging.getLogger("hub.assistant").exception("assistant disabled: could not import")
```

- [ ] **Step 5: Run to verify pass**

Run: `python -m pytest test_assistant_routes.py -q`
Expected: all passed.

- [ ] **Step 6: Run the existing suites to prove nothing else moved**

Run from `access-hub`: `python -m pytest -q -x --ignore=test_assistant_perf.py`; from the repo root: `python -m pytest Timesheet/tests -q`
Expected: the same pass counts as before this plan (Hub 1,198 plus the new assistant tests, Timesheet 131). If an API-reference or route-inventory test fails because of the new routes, regenerate with `python tools/gen_api_reference.py` and re-run.

- [ ] **Step 7: Commit**

```bash
git add access-hub/assistant/routes.py access-hub/main.py access-hub/test_assistant_routes.py
git commit -m "feat(assistant): router and guarded registration"
```

---

### Task 13: The chat widget

**Files:**
- Create: `access-hub/static/assistant.js`, `access-hub/static/assistant-panel.js`
- Modify: `access-hub/templates/dashboard.html`, `Timesheet/templates/timesheet.html` (one line each before `</body>`)
- Test: `access-hub/test_assistant_widget.py`

**Interfaces:**
- Consumes: `/api/assistant/*` (Task 12).
- Produces: `window.__assistantFetch(path, opts)`, `window.__assistantOpen(status)`; script tag `<script src="/static/assistant.js" defer></script>` on both pages.

- [ ] **Step 1: Write the failing tests** (static checks; the JS syntax is checked with Node when it is installed)

```python
# access-hub/test_assistant_widget.py
import shutil
import subprocess
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parent
STATIC = HUB / "static"
TAG = '<script src="/static/assistant.js" defer></script>'


def test_both_pages_load_the_loader_once():
    for page in (HUB / "templates" / "dashboard.html", HUB.parent / "Timesheet" / "templates" / "timesheet.html"):
        assert page.read_text(encoding="utf-8").count(TAG) == 1, page


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("name", ["assistant.js", "assistant-panel.js"])
def test_scripts_are_valid_javascript(name):
    r = subprocess.run(["node", "--check", str(STATIC / name)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_loader_is_small_and_panel_is_lazy():
    loader = (STATIC / "assistant.js").read_text(encoding="utf-8")
    assert len(loader) < 3500
    assert "assistant-panel.js" in loader and "requestIdleCallback" in loader


def test_panel_never_uses_innerhtml():
    assert "innerHTML" not in (STATIC / "assistant-panel.js").read_text(encoding="utf-8")


def test_keeps_the_token_in_the_header_not_the_url():
    loader = (STATIC / "assistant.js").read_text(encoding="utf-8")
    assert 'sessionStorage.getItem("cbf_ts_token")' in loader and "Authorization" in loader and "?token" not in loader
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest test_assistant_widget.py -q`
Expected: FAIL (tag missing, files missing).

- [ ] **Step 3: Write the loader**

```javascript
// access-hub/static/assistant.js  (loader: ~2 KB, adds the button only when the assistant is on or the user can switch it on)
(function () {
  "use strict";
  function token() { try { return sessionStorage.getItem("cbf_ts_token"); } catch (e) { return null; } }
  window.__assistantFetch = function (path, opts) {
    opts = opts || {};
    var h = opts.headers || {};
    var t = token();
    if (t) h["Authorization"] = "Bearer " + t;
    opts.headers = h;
    opts.credentials = "same-origin";
    return fetch("/api/assistant" + path, opts);
  };
  var added = false, tries = 0;
  function add(status) {
    if (added) return;
    added = true;
    var b = document.createElement("button");
    b.type = "button";
    b.textContent = "Ask";
    b.title = "Ask the assistant";
    b.setAttribute("aria-label", "Ask the assistant");
    b.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483000;padding:10px 16px;border-radius:999px;" +
      "border:1px solid rgba(0,0,0,.2);background:#1f6feb;color:#fff;font:600 14px system-ui,sans-serif;cursor:pointer;" +
      "box-shadow:0 2px 8px rgba(0,0,0,.25)";
    var loaded = false;
    b.addEventListener("click", function () {
      if (loaded) { window.__assistantOpen(status); return; }
      var s = document.createElement("script");
      s.src = "/static/assistant-panel.js";
      s.onload = function () { loaded = true; window.__assistantOpen(status); };
      document.head.appendChild(s);
    });
    document.body.appendChild(b);
  }
  function boot() {
    window.__assistantFetch("/status").then(function (r) { return r.ok ? r.json() : null; }).then(function (s) {
      if (s && (s.enabled || s.can_configure)) { add(s); return; }
      if (!added && tries++ < 6) setTimeout(boot, 5000);   // the timesheet signs in without a page reload
    }).catch(function () {});
  }
  if ("requestIdleCallback" in window) requestIdleCallback(boot); else setTimeout(boot, 800);
})();
```

- [ ] **Step 4: Write the panel**

```javascript
// access-hub/static/assistant-panel.js  (the chat panel; answers are always inserted as text, never as HTML)
(function () {
  "use strict";
  var panel = null, list, input;
  function el(tag, css, text) {
    var e = document.createElement(tag);
    if (css) e.style.cssText = css;
    if (text != null) e.textContent = text;
    return e;
  }
  var BUBBLE = "max-width:92%;padding:8px 10px;border-radius:10px;margin:6px 0;white-space:pre-wrap;font:14px/1.4 system-ui,sans-serif;";
  function addBubble(text, mine) {
    var b = el("div", BUBBLE + (mine ? "margin-left:auto;background:#1f6feb;color:#fff;" : "background:rgba(127,127,127,.15);"), text);
    list.appendChild(b);
    list.scrollTop = list.scrollHeight;
    return b;
  }
  function jsonOrNull(r) { return r.json().catch(function () { return null; }); }
  function put(body) {
    return window.__assistantFetch("/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }

  function send(question) {
    question = (question || input.value).trim();
    if (!question) return;
    input.value = "";
    addBubble(question, true);
    var wait = addBubble("Looking that up…", false);
    window.__assistantFetch("/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: question }) })
      .then(function (r) { return jsonOrNull(r).then(function (b) { return { ok: r.ok, status: r.status, body: b }; }); })
      .then(function (res) {
        wait.remove();
        if (!res.ok) {
          var detail = res.body && res.body.detail;
          addBubble(typeof detail === "string" ? detail : "The assistant could not answer (error " + res.status + ").", false);
          return;
        }
        var a = res.body;
        var bubble = addBubble(a.answer, false);
        if (a.source) bubble.appendChild(el("div", "margin-top:6px;font-size:12px;opacity:.7;", a.source));
        (a.options || []).forEach(function (o) {
          if (!o.ask) { return; }
          var btn = el("button", "margin:6px 6px 0 0;padding:3px 8px;border-radius:6px;border:1px solid rgba(127,127,127,.5);background:transparent;color:inherit;cursor:pointer;", o.label);
          btn.type = "button";
          btn.addEventListener("click", function () { send(o.ask); });
          bubble.appendChild(btn);
        });
        if (a.id) {
          var flag = el("button", "display:block;margin-top:6px;padding:0;border:0;background:none;color:inherit;opacity:.6;font-size:12px;text-decoration:underline;cursor:pointer;", "wrong answer?");
          flag.type = "button";
          flag.addEventListener("click", function () {
            window.__assistantFetch("/log/" + a.id + "/flag", { method: "POST" }).then(function () { flag.textContent = "thanks, flagged"; flag.disabled = true; });
          });
          bubble.appendChild(flag);
        }
      })
      .catch(function () { wait.remove(); addBubble("The assistant could not be reached.", false); });
  }

  function offState(status) {
    list.appendChild(el("div", BUBBLE + "background:rgba(127,127,127,.15);", "The assistant is switched off."));
    var on = el("button", "padding:6px 12px;border-radius:6px;border:1px solid rgba(127,127,127,.5);background:#1f6feb;color:#fff;cursor:pointer;", "Turn it on");
    on.type = "button";
    on.addEventListener("click", function () {
      put({ enabled: true }).then(function () { status.enabled = true; panel.remove(); panel = null; build(status); });
    });
    list.appendChild(on);
  }

  function adminBar(status) {
    var row = el("div", "display:flex;gap:10px;align-items:center;padding:6px 10px;border-top:1px solid rgba(127,127,127,.3);font:12px system-ui,sans-serif;");
    var model = document.createElement("input");
    model.type = "checkbox";
    model.checked = !!status.model_enabled;
    model.addEventListener("change", function () { put({ model_enabled: model.checked }); });
    var lbl = el("label", "display:flex;gap:4px;align-items:center;cursor:pointer;");
    lbl.appendChild(model);
    lbl.appendChild(document.createTextNode("Use local model"));
    var off = el("button", "margin-left:auto;padding:2px 8px;border:1px solid rgba(127,127,127,.5);border-radius:6px;background:transparent;color:inherit;cursor:pointer;", "Switch assistant off");
    off.type = "button";
    off.addEventListener("click", function () {
      put({ enabled: false }).then(function () { status.enabled = false; panel.remove(); panel = null; build(status); });
    });
    row.appendChild(lbl);
    row.appendChild(off);
    return row;
  }

  function ready(status) {
    addBubble("Hello! Ask me about a quote, someone's clock hours, your own hours, or the weekly report.", false);
    (status.examples || []).forEach(function (ex) {
      var b = el("button", "display:block;margin:3px 0;padding:0;border:0;background:none;color:inherit;opacity:.75;text-align:left;font:13px system-ui,sans-serif;text-decoration:underline;cursor:pointer;", ex);
      b.type = "button";
      b.addEventListener("click", function () { send(ex); });
      list.appendChild(b);
    });
  }

  function build(status) {
    panel = el("div", "position:fixed;right:16px;bottom:64px;z-index:2147483000;width:min(380px,calc(100vw - 32px));height:min(520px,70vh);display:flex;flex-direction:column;" +
      "background:Canvas;color:CanvasText;border:1px solid rgba(127,127,127,.5);border-radius:12px;box-shadow:0 8px 28px rgba(0,0,0,.3);overflow:hidden;");
    var head = el("div", "display:flex;align-items:center;padding:8px 10px;border-bottom:1px solid rgba(127,127,127,.3);font:600 14px system-ui,sans-serif;");
    head.appendChild(el("span", "", "Assistant"));
    var close = el("button", "margin-left:auto;border:0;background:none;color:inherit;font-size:18px;cursor:pointer;", "×");
    close.type = "button";
    close.setAttribute("aria-label", "Close");
    close.addEventListener("click", function () { panel.style.display = "none"; });
    head.appendChild(close);
    list = el("div", "flex:1;overflow:auto;padding:8px 10px;");
    var form = el("form", "display:flex;gap:6px;padding:8px 10px;border-top:1px solid rgba(127,127,127,.3);");
    input = document.createElement("input");
    input.type = "text";
    input.maxLength = 300;
    input.placeholder = "Ask a question…";
    input.style.cssText = "flex:1;padding:7px 9px;border-radius:8px;border:1px solid rgba(127,127,127,.5);background:transparent;color:inherit;font:14px system-ui,sans-serif;";
    var go = el("button", "padding:7px 12px;border-radius:8px;border:0;background:#1f6feb;color:#fff;font:600 14px system-ui,sans-serif;cursor:pointer;", "Send");
    go.type = "submit";
    form.appendChild(input);
    form.appendChild(go);
    form.addEventListener("submit", function (e) { e.preventDefault(); send(); });
    panel.appendChild(head);
    panel.appendChild(list);
    if (status.enabled) panel.appendChild(form);
    if (status.can_configure) panel.appendChild(adminBar(status));
    document.body.appendChild(panel);
    if (status.enabled) ready(status); else offState(status);
    input.focus();
  }

  window.__assistantOpen = function (status) {
    if (!panel) { build(status); return; }
    panel.style.display = panel.style.display === "none" ? "flex" : "none";
    if (panel.style.display !== "none" && input) input.focus();
  };
})();
```

- [ ] **Step 5: Add the script tag to both pages**

In `access-hub/templates/dashboard.html` and `Timesheet/templates/timesheet.html`, insert this line immediately before the closing `</body>` tag (exactly once per file):

```html
<script src="/static/assistant.js" defer></script>
```

- [ ] **Step 6: Keep the packaged template copies in step**

Run (from the repo root): `python .claude/sync_resources.py`
Then, from `access-hub`: `python -m pytest -q -k "resources or template"` (the suite has a test that the `module-src\resources` copies equal the sources).
Expected: PASS.

- [ ] **Step 7: Check the templates' inline scripts still parse**

Run: `node .claude/jscheck.cjs access-hub/templates/dashboard.html Timesheet/templates/timesheet.html`
Expected: every script reports `OK`.

- [ ] **Step 8: Run to verify pass**

Run: `python -m pytest test_assistant_widget.py -q`
Expected: all passed.

- [ ] **Step 9: Look at it once in the browser**

Start the Hub with the preview tool (`preview_start`, dev server from `.claude/launch.json`), sign in as the owner on `/dashboard`, confirm the **Ask** button appears (the assistant is off by default, so the panel shows "The assistant is switched off. Turn it on"), turn it on, ask "report for this week" and "status of quote 1570", and read the console for errors. Then open `/timesheet`, sign in as a worker, ask "how many hours did I work this week". Take a screenshot of each answer for the owner. Switch the assistant back off afterwards on this dev copy unless the owner wants it left on.

- [ ] **Step 10: Commit**

```bash
git add access-hub/static/assistant.js access-hub/static/assistant-panel.js access-hub/templates/dashboard.html Timesheet/templates/timesheet.html access-hub/test_assistant_widget.py
git status --short
```
`git status` will also list the `module-src` copies of the two templates that the sync step changed; add those by their exact paths, then:
```bash
git commit -m "feat(assistant): chat widget on the dashboard and timesheet pages"
```

---

### Task 14: Release gates and packaging configuration

**Files:**
- Modify: `deploy/installer/hub.spec` (one line)
- Create: `access-hub/test_assistant_volume.py`
- Create: `docs/assistant-operations.md` (short operator note)

**Interfaces:**
- Consumes: Task 0's timing test, every earlier task.

- [ ] **Step 1: Include the package in the packaged Hub**

In `deploy/installer/hub.spec`, directly after the line `hiddenimports += collect_submodules("mailer")` add:

```python
hiddenimports += collect_submodules("assistant")
```

Then read the `datas = [` block (around line 34) and confirm `access-hub/static` is included as a whole directory. If static files are listed one by one, add `assistant.js` and `assistant-panel.js` the same way as the existing entries.

- [ ] **Step 2: Write the volume test** (a year of data for 25 workers; answers must stay fast)

```python
# access-hub/test_assistant_volume.py
import time
from datetime import date, timedelta

import pytest

from Timesheet import db as tdb, weeks
from assistant import dates, lookups_time

TODAY = date(2026, 11, 2)
NAMES = [f"Worker {i:02d}" for i in range(25)]


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("vol") / "vol.db")
    tdb.init_db(path)
    c = tdb.get_connection(path)
    with c:
        for i, n in enumerate(NAMES):
            c.execute("INSERT INTO employees (emp_id, name, role, active, contact_id) VALUES (?,?,?,?,?)", (f"V{i:02d}", n, "employee", 1, 8000 + i))
        for w in range(52):
            ws = weeks.week_start(TODAY) - timedelta(days=7 * w)
            for i, n in enumerate(NAMES):
                for d in range(1, 6):
                    day = ws + timedelta(days=d)
                    c.execute("INSERT INTO clock_events (employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) VALUES (?,?,?,?,?,?,?)",
                              (n, day.isoformat(), f"{day.isoformat()}T07:00:00", f"{day.isoformat()}T15:30:00", 0, 8.0, "2026-01-01T00:00:00"))
                c.execute("INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, week_start, week_no, year, "
                          "status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (f"V{i:02d}-{w:02d}", n, "TestJob", "FAB", "", 0, 8, 8, 8, 8, 8, 0, 40, ws.isoformat(), weeks.week_number(ws), ws.year, "",
                           "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
    yield c
    c.close()


def _seconds(fn):
    t = time.perf_counter()
    fn()
    return time.perf_counter() - t


def test_a_day_for_one_worker_is_fast_on_a_year_of_data(conn):
    spec = dates.parse("last friday", TODAY)
    assert _seconds(lambda: lookups_time.person_hours(conn, "Worker 07", spec)) < 1.0


def test_the_weekly_report_for_the_whole_shop_is_fast(conn):
    ws = weeks.week_start(TODAY) - timedelta(days=7)
    assert _seconds(lambda: lookups_time.week_report(conn, ws, {"clock": True, "timeoff": True, "quotes": False})) < 1.0
```

Run: `python -m pytest test_assistant_volume.py -q`
Expected: 2 passed. If either exceeds 1 second, profile `timesheets.load_week` for that call (it may lack an index on `clock_events (work_date)`) and report it to the owner before changing any existing code.

- [ ] **Step 3: Existing-endpoint timing gate**

Run (PowerShell, from `access-hub`): `$env:ASSISTANT_PERF_BASELINE="../.claude/assistant_perf_baseline.json"; python -m pytest test_assistant_perf.py -q -s`
Expected: PASS (no endpoint's median more than 20 percent or 15 ms above the Task 0 baseline). This is the shipped state: the assistant's routes are mounted and the assistant is switched off.

- [ ] **Step 4: Model-load gate (manual, needs Ollama and a model pulled)**

On the developer laptop: start a model loop in one terminal (`ollama run qwen2.5:7b` and ask it long questions) and run the Step 3 command in another while it generates. Record the medians. Expected: still within the gate; if not, lower `ASSISTANT_MODEL_THREADS` (try 2) and repeat. Put the result in `docs/assistant-operations.md`.

- [ ] **Step 5: Score the real models** (manual)

Run: `python tools/score_assistant_model.py qwen2.5:3b` then `python tools/score_assistant_model.py qwen2.5:7b`
Record accuracy and median latency in `docs/assistant-operations.md` and choose the smallest model that gets every question in the set right. Update the default of `MODEL` in `assistant/model_client.py` to that model.

- [ ] **Step 5b: Check on the client's own PC before the model is switched on there** (manual, with the owner)

The client PC (name CBFSS) is an Intel Xeon W-2123 (4 cores, 8 threads, 3.6 GHz), 64 GB RAM and an AMD Radeon Pro WX 5100 graphics card (8 GB, driver 31.0.21018.6011 of 8/24/2023). On such a CPU a 7B model is slow (expect roughly 10 to 25 seconds per answer, near the 20-second timeout), a 3B model about twice as fast. The WX 5100 is an older AMD card (Polaris) that Ollama's standard AMD support does not list, so the graphics card may not be used at all.
1. Install Ollama on that PC and run `python tools/score_assistant_model.py qwen2.5:3b` and then `qwen2.5:7b` there. Record the median and slowest times.
2. Try the graphics card: set the machine environment variable `OLLAMA_VULKAN=1` (needs a recent Ollama), restart Ollama, run the 7B scoring again, and watch the GPU in Task Manager. If times drop below 5 seconds, keep it; if the card is not used or errors, remove the variable and stay on the CPU.
3. Set `ASSISTANT_MODEL_THREADS=3` on that PC (leave cores for the Hub and Access) and repeat the Step 3 and Step 4 timing gates there while the model is working.
4. Decide with the owner: if the 3B model gets every question in the set right, use it; if answers are still slower than about 15 seconds, leave `assistant_model_enabled` off and rely on the pattern matcher alone. Write the decision and the numbers in `docs/assistant-operations.md`.

- [ ] **Step 6: Operator note**

Create `docs/assistant-operations.md` with these headings and the facts discovered in Steps 4 and 5: what the assistant answers (the four lookups and the example questions), how to switch it on and off (the Ask button as the dashboard owner, or `PUT /api/assistant/settings`), how to install the local model (install Ollama, `ollama pull <model>`, set `ASSISTANT_MODEL` in `hub.env` if different from the default, turn on "Use local model"), where the log is (`assistant.db` next to `timesheet.db`, 90 days), what to do when answers are slow (turn the model off, lower `ASSISTANT_MODEL_THREADS`), and the measured numbers from Steps 3 to 5.

- [ ] **Step 7: Full regression run**

Run from `access-hub`: `python -m pytest -q`; from the repo root: `python -m pytest Timesheet/tests -q`; and the update-engine and Manager suites as before (`python -m pytest deploy/installer deploy/manager -q`).
Expected: every suite passes with its previous count plus the new assistant tests (Hub 1,198 plus new, Timesheet 131).

- [ ] **Step 8: Commit**

```bash
git add deploy/installer/hub.spec access-hub/test_assistant_volume.py docs/assistant-operations.md access-hub/assistant/model_client.py
git commit -m "chore(assistant): package config, volume tests and operator note"
```

- [ ] **Step 9: Stop here**

Do not build an update package, installer or delivery folder. Report to the owner: the test counts, the timing comparison, the model scores, and the screenshots from Task 13. The owner decides when to package.

---

## Self-review against the spec

| Spec section | Where it is built |
|---|---|
| 2 decisions 1 to 7 | Tasks 12 and 13 (web pages only), 5 and 7 (quote rule), 3 and 11 (live data only), 3 and 8 (model translates, code writes), 10 (local model), whole plan read-only, no training anywhere |
| 4 units and flow | Tasks 3 (`interpret`), 4 (`resolve`), 5 (`guard`), 6 and 7 (`lookups`), 8 (`answer`), 9 (`audit`), 10 (`model_client`), 11 (`engine`), 12 (router) |
| 4 "who is asking" | Task 1 (`identity`) |
| 5 four lookups and permission rules | Tasks 5, 6, 7, 11; the fixed texts are asserted verbatim in Tasks 5 and 11 |
| 6 questions, names, dates | Tasks 2, 3, 4; model scoring Tasks 10 and 14 |
| 7 fixed replies | Task 8 (texts), Task 11 (flow) |
| 8 the screen | Task 13 |
| 9 privacy, log, switches | Tasks 1 (settings), 9 (log, purge), 12 (404 when off, admin-only log) |
| 10 testing | permission matrix Task 5; question set Task 3; scoring script Task 10; dates and names Tasks 2 and 4; templates Task 8; failure paths Tasks 10 and 11 |
| 11 packaging and rollout | Task 14 (`hub.spec`), default off in Task 1 |
| 13 no regression | Tasks 0 and 14 (timing gates), 12 (guarded registration), 9 (own log file), 10 (gate, timeout, thread cap), 13 (lazy panel), volume test Task 14 |

**Decisions made while planning that the spec left open** (flagged so you can overrule them):
1. "As of" uses the mirror's `jobs_synced_at` time, the only refresh timestamp the Hub keeps; if it is missing the source line simply omits "as of".
2. The weekly report shows the quotes-by-status line, and time-off and clock figures, only to askers who may see them; a supervisor therefore gets logged hours but no quote counts (the spec's table listed quotes in the report without saying who sees them).
3. The "dashboard user" is the single owner session (the Hub has one shared dashboard login); the owner may ask everything, but "my hours" asks for a name because the owner has no timesheet.
4. The chat button loads a ~2 KB script and makes one small status request after the page is idle; the panel script loads only when the button is clicked.
5. Both assistant switches default to off, so installing the update changes nothing until the owner turns the assistant on.
6. Former (inactive) workers are not found by name in version 1.
