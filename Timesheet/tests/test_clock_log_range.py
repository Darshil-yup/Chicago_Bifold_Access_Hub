"""The Clock log tab: everyone's punches over a date range, filtered by date, week and employee (action log item 3).

GET /api/timesheet/clock/log is the range version of /clock/daily: newest day first, one line per punch, totals for the whole
filtered range, paged. Every test uses a temporary database and the real login route.
"""
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Timesheet import auth, db as tdb, weeks

URL = "/api/timesheet/clock/log"
TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "timesheet.html"
WS = weeks.week_start(date.today())          # this week's Sunday
SUN, MON, TUE = WS, WS + timedelta(days=1), WS + timedelta(days=2)
PREV_MON = WS - timedelta(days=6)            # a Monday of last week


@pytest.fixture()
def client(tmp_path, monkeypatch):
    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)
    conn = tdb.get_connection(path)
    with conn:
        for emp_id, name, pin, role, active in [("CL", "Chris", "8026", "employee", 1), ("EI", "Emanuel", "8018", "employee", 1),
                                                ("SM", "Sam", "1111", "supervisor", 1), ("AD", "Adele", "2222", "employee", 1),
                                                ("OLD", "Gone", "3333", "employee", 0)]:
            conn.execute("INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES (?,?,?,?,?)",
                         (emp_id, name, auth.hash_secret(pin), role, active))
        # Adele may see everyone's clock this week but not earlier weeks
        conn.execute("INSERT INTO access_overrides (employee, resource, permission, allow_self, allow_others) VALUES ('Adele','ClockLog','ViewCurrent',1,1)")
        conn.execute("INSERT INTO access_overrides (employee, resource, permission, allow_self, allow_others) VALUES ('Adele','ClockLog','ViewPrevious',1,0)")
    conn.close()
    from Timesheet.routes import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _punch(employee, day, hours=8.0, cin="07:00:00", cout="15:30:00", no_lunch=0):
    conn = tdb.get_connection()
    with conn:
        conn.execute("INSERT INTO clock_events (employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) VALUES (?,?,?,?,?,?,'x')",
                     (employee, day.isoformat(), f"{day.isoformat()}T{cin}" if cin else None,
                      f"{day.isoformat()}T{cout}" if cout else None, no_lunch, hours))
    conn.close()


def _get(client, who="Sam", pin="1111", **params):
    r = client.post("/api/timesheet/auth/login", json={"name": who, "pin": pin})
    assert r.status_code == 200, r.text
    return client.get(URL, params=params, headers={"Authorization": "Bearer " + r.json()["token"]})


def _ok(client, **params):
    r = _get(client, **params)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_default_range_is_the_current_week(client):
    _punch("Chris", MON)
    _punch("Chris", PREV_MON)                    # last week: left out
    d = _ok(client)
    assert (d["from"], d["to"]) == (SUN.isoformat(), (SUN + timedelta(days=6)).isoformat())
    assert d["employee"] == "" and d["clamped"] is False
    assert [r["date"] for r in d["rows"] if r["clock_in"]] == [MON.isoformat()]


def test_a_row_carries_the_fields_the_page_shows(client):
    _punch("Chris", MON, hours=7.5, no_lunch=1)
    _punch("Emanuel", MON, cout=None, hours=None)
    rows = {r["employee"]: r for r in _ok(client, employee="", **{"from": MON.isoformat(), "to": TUE.isoformat()})["rows"]}
    c, e = rows["Chris"], rows["Emanuel"]
    assert (c["date"], c["weekday"], c["week_start"], c["hours"]) == (MON.isoformat(), "Mon", WS.isoformat(), 7.5)
    assert c["lunch_taken"] is False and c["open"] is False and c["clock_in"].endswith("07:00:00")
    assert e["open"] is True and e["clock_out"] is None and e["lunch_taken"] is True


def test_filter_by_employee_and_it_is_case_insensitive(client):
    _punch("Chris", MON)
    _punch("Emanuel", MON, hours=6.0)
    d = _ok(client, employee="emanuel", **{"from": MON.isoformat(), "to": MON.isoformat()})
    assert [r["employee"] for r in d["rows"]] == ["Emanuel"] and d["total_hours"] == 6.0 and d["workers"] == 1
    assert d["employee"] == "emanuel"
    assert {r["employee"] for r in _ok(client, employee=" ", **{"from": MON.isoformat(), "to": MON.isoformat()})["rows"]} >= {"Chris", "Emanuel"}


def test_filter_by_from_and_to(client):
    for n in range(4):
        _punch("Chris", SUN + timedelta(days=n))
    d = _ok(client, **{"from": MON.isoformat(), "to": TUE.isoformat()}, employee="Chris")
    assert [r["date"] for r in d["rows"]] == [TUE.isoformat(), MON.isoformat()] and d["days"] == 2


def test_filter_by_week(client):
    _punch("Chris", MON)
    _punch("Chris", PREV_MON, hours=5.0)
    last = WS - timedelta(days=7)
    d = _ok(client, **{"from": last.isoformat(), "to": (last + timedelta(days=6)).isoformat()})
    assert [r["date"] for r in d["rows"]] == [PREV_MON.isoformat()] and d["week_totals"] == {last.isoformat(): 5.0}


def test_newest_day_first_then_name_order(client):
    _punch("emanuel", MON)
    _punch("Chris", MON)
    _punch("Sam", TUE)
    _punch("Chris", TUE)
    d = _ok(client, **{"from": MON.isoformat(), "to": TUE.isoformat()})
    assert [(r["date"], r["employee"]) for r in d["rows"]] == [(TUE.isoformat(), "Chris"), (TUE.isoformat(), "Sam"),
                                                               (MON.isoformat(), "Chris"), (MON.isoformat(), "emanuel")]


def test_totals_cover_the_whole_range_not_only_the_page(client):
    _punch("Chris", MON, hours=8.0)
    _punch("Chris", TUE, hours=7.0)
    _punch("Emanuel", TUE, hours=4.0)
    _punch("Chris", PREV_MON, hours=6.0)
    last = WS - timedelta(days=7)
    d = _ok(client, **{"from": last.isoformat(), "to": TUE.isoformat()}, page_size=1)
    assert len(d["rows"]) == 1 and d["total"] == 4 and d["pages"] == 4
    assert (d["days"], d["workers"], d["total_hours"]) == (4, 2, 25.0)
    assert d["week_totals"] == {WS.isoformat(): 19.0, last.isoformat(): 6.0}


def test_paging(client):
    for n in range(5):
        _punch("Chris", SUN + timedelta(days=n))
    q = {"from": SUN.isoformat(), "to": (SUN + timedelta(days=6)).isoformat(), "employee": "Chris", "page_size": 2}
    p1, p2, p3 = (_ok(client, page=n, **q) for n in (1, 2, 3))
    assert [len(p["rows"]) for p in (p1, p2, p3)] == [2, 2, 1]
    assert (p1["total"], p1["pages"], p2["page"], p1["page_size"]) == (5, 3, 2, 2)
    assert [r["date"] for r in p1["rows"] + p2["rows"] + p3["rows"]] == sorted((r["date"] for r in p1["rows"] + p2["rows"] + p3["rows"]), reverse=True)
    assert _get(client, page=0).status_code == 422 and _get(client, page_size=201).status_code == 422


def test_from_after_to_is_swapped(client):
    _punch("Chris", MON)
    d = _ok(client, **{"from": TUE.isoformat(), "to": MON.isoformat()}, employee="Chris")
    assert (d["from"], d["to"]) == (MON.isoformat(), TUE.isoformat()) and d["days"] == 1


def test_a_bad_date_is_refused(client):
    assert _get(client, **{"from": "10/25/2026"}).status_code == 400
    assert _get(client, **{"to": "nope"}).status_code == 400


def test_without_view_previous_weeks_the_log_starts_at_this_week(client):
    _punch("Chris", MON)
    _punch("Chris", PREV_MON)
    d = _ok(client, who="Adele", pin="2222", **{"from": PREV_MON.isoformat(), "to": TUE.isoformat()})
    assert d["clamped"] is True and d["from"] == SUN.isoformat()
    assert [r["date"] for r in d["rows"] if r["clock_in"]] == [MON.isoformat()]
    # inside this week nothing is clamped
    assert _ok(client, who="Adele", pin="2222")["clamped"] is False
    # the supervisor may see earlier weeks
    assert _ok(client, **{"from": PREV_MON.isoformat()})["clamped"] is False


def test_a_worker_who_may_not_see_everyones_clock_is_refused(client):
    assert _get(client, who="Chris", pin="8026").status_code == 403


def test_one_day_lists_roster_workers_with_no_punch_but_a_range_does_not(client):
    _punch("Chris", MON)
    one = _ok(client, **{"from": MON.isoformat(), "to": MON.isoformat()})
    by = {r["employee"]: r for r in one["rows"]}
    assert set(by) == {"Chris", "Emanuel", "Sam", "Adele"}             # active roster only; "Gone" is inactive
    assert by["Emanuel"]["clock_in"] is None and by["Emanuel"]["hours"] is None and by["Emanuel"]["state"] == "none"
    assert by["Chris"]["state"] == "out"
    assert one["days"] == 1 and one["workers"] == 1 and one["total_hours"] == 8.0      # totals count punches only
    many = _ok(client, **{"from": MON.isoformat(), "to": TUE.isoformat()})
    assert [r["employee"] for r in many["rows"]] == ["Chris"]
    # a chosen employee is never padded
    assert [r["employee"] for r in _ok(client, employee="Emanuel", **{"from": MON.isoformat(), "to": MON.isoformat()})["rows"]] == []


def test_the_page_has_the_range_filters():
    page = TEMPLATE.read_text(encoding="utf-8")
    for ident in ("clFrom", "clTo", "clWeekPrev", "clWeekNext", "clWeekLabel", "clThisWeek", "cl90", "clYear", "clEmployee",
                  "clPagePrev", "clPageNext", "clPageInfo", "clockLogSummary", "clockLogTable"):
        assert f'id="{ident}"' in page, ident
    assert "/clock/log?" in page
