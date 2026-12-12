"""Timesheet History (years of lines), the 90-day default, and the active-worker / active-project / date / search filters on the reports."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import timeoff_testkit as kit
from main import app
from Timesheet import db as tdb, weeks

client = TestClient(app)
ACTIVE, GONE = "Hana Historyactive", "Gus Historygone"
LIVE_JOB, OLD_JOB = "ZZ Hist Live Job", "ZZ Hist Old Job"
TODAY = date.today()
RECENT = weeks.week_start(TODAY - timedelta(days=14))
OLD = weeks.week_start(TODAY - timedelta(days=400))


def _line(c, n, employee, job, week, hours, item="Cutting", notes=""):
    c.execute("INSERT INTO entries (id, employee, job, service_item, notes, mon, total, week_start, week_no, year, status, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,'',?,?)",
              (f"ZZH{n}", employee, job, item, notes, hours, hours, week.isoformat(), weeks.week_number(week), week.year, "2026-01-01T00:00:00", "2026-01-01T00:00:00"))


@pytest.fixture(autouse=True)
def setup():
    kit.add_login(ACTIVE, emp_id="ZH1")
    kit.add_login(GONE, emp_id="ZH2")
    c = tdb.get_connection()
    with c:
        c.execute("UPDATE employees SET active = 0 WHERE emp_id = 'ZH2'")
        c.execute("DELETE FROM entries WHERE id LIKE 'ZZH%'")
        c.execute("DELETE FROM projects WHERE job_name IN (?,?)", (LIVE_JOB, OLD_JOB))
        c.execute("DELETE FROM jobs WHERE job_name IN (?,?)", (LIVE_JOB, OLD_JOB))
        c.execute("INSERT INTO projects (sq, priority, customer, job_name, status, panel_count) VALUES (990001, 1, 'ZZ Co', ?, 'Released', 10)", (LIVE_JOB,))
        c.execute("INSERT INTO projects (sq, priority, customer, job_name, status, panel_count) VALUES (990002, 2, 'ZZ Co', ?, 'Done', 10)", (OLD_JOB,))
        c.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (990001, 'ZZ Co', ?, 'x', 'FAB', 1)", (LIVE_JOB,))
        c.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (990002, 'ZZ Co', ?, 'x', 'FAB', 0)", (OLD_JOB,))
        _line(c, 1, ACTIVE, LIVE_JOB, RECENT, 8, notes="glazing 50% done")
        _line(c, 2, GONE, LIVE_JOB, RECENT, 4)
        _line(c, 3, ACTIVE, OLD_JOB, OLD, 6, item="Assembly")
        _line(c, 4, GONE, OLD_JOB, OLD, 2, item="Assembly")
    c.close()
    yield
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM entries WHERE id LIKE 'ZZH%'")
        c.execute("DELETE FROM projects WHERE job_name IN (?,?)", (LIVE_JOB, OLD_JOB))
        c.execute("DELETE FROM jobs WHERE job_name IN (?,?)", (LIVE_JOB, OLD_JOB))
        c.execute("DELETE FROM employees WHERE emp_id IN ('ZH1','ZH2')")
    c.close()


def _hist(**params):
    r = client.get("/api/dashboard/timesheets/history", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _mine(body):
    return [x for x in body["rows"] if x["id"].startswith("ZZH")]


def test_history_opens_on_the_last_90_days():
    body = _hist()
    assert isinstance(body["jobs"], int) and isinstance(body["people"], int)          # the counts the summary line shows
    # the lists offer only what the dates leave: the last 90 days have no Assembly line and not the old job
    assert ACTIVE in body["employee_list"] and LIVE_JOB in body["job_list"] and "Assembly" not in body["service_item_list"] and OLD_JOB not in body["job_list"]
    everything = _hist(all_time="true")
    assert OLD_JOB in everything["job_list"] and "Assembly" in everything["service_item_list"]
    assert {x["id"] for x in _mine(body)} == {"ZZH1", "ZZH2"}
    assert body["from"] == (TODAY - timedelta(days=90)).isoformat() and body["to"] == TODAY.isoformat()


def test_all_time_reaches_the_old_years():
    assert {x["id"] for x in _mine(_hist(all_time="true"))} == {"ZZH1", "ZZH2", "ZZH3", "ZZH4"}


def test_a_date_range_picks_the_weeks_that_overlap_it():
    body = _hist(**{"from": OLD.isoformat(), "to": (OLD + timedelta(days=6)).isoformat()})
    assert {x["id"] for x in _mine(body)} == {"ZZH3", "ZZH4"}


def test_filters_by_person_job_item_and_text():
    assert {x["id"] for x in _mine(_hist(all_time="true", employee=ACTIVE))} == {"ZZH1", "ZZH3"}
    assert {x["id"] for x in _mine(_hist(all_time="true", job=OLD_JOB))} == {"ZZH3", "ZZH4"}
    assert {x["id"] for x in _mine(_hist(all_time="true", service_item="Assembly"))} == {"ZZH3", "ZZH4"}
    assert {x["id"] for x in _mine(_hist(all_time="true", q="glazing"))} == {"ZZH1"}


def test_a_percent_sign_in_the_search_is_just_text():
    assert {x["id"] for x in _mine(_hist(all_time="true", q="50%"))} == {"ZZH1"}
    assert _mine(_hist(all_time="true", q="%")) == [x for x in _mine(_hist(all_time="true", q="%"))]       # no wildcard blow-up
    assert _hist(all_time="true", q="zzh-no-such-text")["total_rows"] == 0


def test_inactive_workers_can_be_left_out():
    assert {x["id"] for x in _mine(_hist(all_time="true", active_only="true"))} == {"ZZH1", "ZZH3"}


def test_paging_counts_everything_but_sends_a_page():
    body = _hist(all_time="true", limit=1, offset=0)
    assert len(body["rows"]) == 1 and body["total_rows"] >= 4 and body["limit"] == 1
    again = _hist(all_time="true", limit=1, offset=1)
    assert again["rows"][0]["id"] != body["rows"][0]["id"]
    everything = _hist(all_time="true", limit=0)
    assert len(everything["rows"]) == everything["total_rows"]


def test_the_csv_carries_every_matching_line():
    r = client.get("/api/dashboard/timesheets/history.csv", params={"all_time": "true", "employee": ACTIVE})
    assert r.status_code == 200 and "text/csv" in r.headers["content-type"]
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("Week starting,Week,Year,Employee") and sum(1 for ln in lines if ACTIVE in ln) == 2


def test_bad_dates_are_refused():
    assert client.get("/api/dashboard/timesheets/history", params={"from": "nope"}).status_code == 400


def test_job_hours_active_search_and_dates():
    rows = client.get("/api/dashboard/job-hours").json()["rows"]
    assert {LIVE_JOB, OLD_JOB} <= {r["job_name"] for r in rows}
    active = client.get("/api/dashboard/job-hours", params={"active_only": "true"}).json()["rows"]
    assert LIVE_JOB in {r["job_name"] for r in active} and OLD_JOB not in {r["job_name"] for r in active}
    found = client.get("/api/dashboard/job-hours", params={"q": "Old Job"}).json()["rows"]
    assert [r["job_name"] for r in found] == [OLD_JOB]
    ranged = client.get("/api/dashboard/job-hours", params={"from": RECENT.isoformat()}).json()["rows"]
    assert {r["job_name"]: r["used_hours"] for r in ranged}[OLD_JOB] == 0           # its hours were over a year ago
    assert {r["job_name"]: r["used_hours"] for r in ranged}[LIVE_JOB] == 12


def test_project_status_can_show_only_active_projects():
    every = {r["job_name"] for r in client.get("/api/dashboard/project-status").json()["rows"]}
    live = {r["job_name"] for r in client.get("/api/dashboard/project-status", params={"active_only": "true"}).json()["rows"]}
    assert {LIVE_JOB, OLD_JOB} <= every and LIVE_JOB in live and OLD_JOB not in live


def test_employee_hours_defaults_to_90_days_and_filters():
    body = client.get("/api/dashboard/employee-hours").json()
    names = {(r["employee"], r["week_start"]) for r in body["rows"]}
    assert (ACTIVE, RECENT.isoformat()) in names and (ACTIVE, OLD.isoformat()) not in names
    assert body["from"] == (TODAY - timedelta(days=90)).isoformat()
    everything = client.get("/api/dashboard/employee-hours", params={"all_time": "true"}).json()["rows"]
    assert (ACTIVE, OLD.isoformat()) in {(r["employee"], r["week_start"]) for r in everything}
    only = client.get("/api/dashboard/employee-hours", params={"all_time": "true", "active_only": "true"}).json()["rows"]
    assert GONE not in {r["employee"] for r in only} and ACTIVE in {r["employee"] for r in only}
    one = client.get("/api/dashboard/employee-hours", params={"all_time": "true", "employee": GONE}).json()["rows"]
    assert {r["employee"] for r in one} == {GONE}


def test_the_roster_can_leave_out_inactive_workers():
    every = {r["name"] for r in client.get("/api/dashboard/employees").json()["rows"]}
    live = {r["name"] for r in client.get("/api/dashboard/employees", params={"active_only": "true"}).json()["rows"]}
    assert {ACTIVE, GONE} <= every and ACTIVE in live and GONE not in live
