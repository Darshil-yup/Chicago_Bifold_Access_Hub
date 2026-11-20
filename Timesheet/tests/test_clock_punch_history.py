"""A repeat clock-in / clock-out asks before replacing the earlier punch, and every punch is kept in a history (action log item 34).

The history (clock_punch_log) is an audit trail, never a source of hours: the timesheet, paid hours, the clock log and the Access sync
all keep reading the single effective value in clock_events.
"""
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Timesheet import auth, db as tdb, timesheets, weeks

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "timesheet.html"
DAY = datetime(2026, 7, 6, 7, 2)           # a Monday


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)
    conn = tdb.get_connection(path)
    with conn:
        for emp_id, name, pin, role in [("CL", "Chris", "8026", "employee"), ("EI", "Emanuel", "8018", "employee"),
                                        ("SM", "Sam", "1111", "supervisor"), ("BO", "Boss", "9999", "admin")]:
            conn.execute("INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES (?,?,?,?,1)",
                         (emp_id, name, auth.hash_secret(pin), role))
    conn.close()
    return path


@pytest.fixture()
def client(db):
    from Timesheet.routes import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _hdr(client, who, pin):
    r = client.post("/api/timesheet/auth/login", json={"name": who, "pin": pin})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def _log(employee="Chris", day=None):
    conn = tdb.get_connection()
    try:
        sql, args = "SELECT * FROM clock_punch_log WHERE employee = ?", [employee]
        if day:
            sql += " AND work_date = ?"
            args.append(day)
        return [dict(r) for r in conn.execute(sql + " ORDER BY id", args)]
    finally:
        conn.close()


# ── unit: timesheets.punch ──────────────────────────────────────────────────

def test_first_punch_has_no_prompt_and_one_in_record(db):
    res = timesheets.punch("Chris", "in", when=DAY)
    assert res["clock_in"] == "2026-07-06T07:02:00"
    rows = _log()
    assert len(rows) == 1
    r = rows[0]
    assert (r["action"], r["old_value"], r["new_value"], r["replaced"], r["source"], r["actor"]) == \
        ("in", None, "2026-07-06T07:02:00", 0, "self", "Chris")
    assert r["work_date"] == "2026-07-06" and r["logged_at"]


def test_repeat_clock_in_is_refused_and_changes_nothing(db):
    timesheets.punch("Chris", "in", when=DAY)
    with pytest.raises(timesheets.PunchExists) as e:
        timesheets.punch("Chris", "in", when=DAY.replace(hour=7, minute=45))
    assert e.value.attempted == "in"
    assert e.value.existing == {"clock_in": "2026-07-06T07:02:00", "clock_out": None}
    assert e.value.at == "2026-07-06T07:45:00"
    assert timesheets.today_punch("Chris", on=DAY.date())["clock_in"] == "2026-07-06T07:02:00"
    assert len(_log()) == 1


def test_confirmed_clock_in_replaces_and_keeps_both_records(db):
    timesheets.punch("Chris", "in", when=DAY)
    res = timesheets.punch("Chris", "in", when=DAY.replace(minute=45), confirm_overwrite=True)
    assert res["clock_in"] == "2026-07-06T07:45:00"
    first, second = _log()
    assert (first["new_value"], first["replaced"]) == ("2026-07-06T07:02:00", 1)
    assert (second["action"], second["old_value"], second["new_value"], second["replaced"]) == ("in", "2026-07-06T07:02:00", "2026-07-06T07:45:00", 0)


def test_repeat_clock_out_is_refused_then_replaced_when_confirmed(db):
    timesheets.punch("Chris", "in", when=DAY)
    timesheets.punch("Chris", "out", when=DAY.replace(hour=15, minute=30))
    with pytest.raises(timesheets.PunchExists) as e:
        timesheets.punch("Chris", "out", when=DAY.replace(hour=16, minute=0))
    assert e.value.attempted == "out" and e.value.existing["clock_out"] == "2026-07-06T15:30:00"
    assert timesheets.today_punch("Chris", on=DAY.date())["clock_out"] == "2026-07-06T15:30:00"
    timesheets.punch("Chris", "out", when=DAY.replace(hour=16, minute=0), confirm_overwrite=True)
    assert timesheets.today_punch("Chris", on=DAY.date())["clock_out"] == "2026-07-06T16:00:00"
    outs = [r for r in _log() if r["action"] == "out"]
    assert [(r["new_value"], r["replaced"]) for r in outs] == [("2026-07-06T15:30:00", 1), ("2026-07-06T16:00:00", 0)]


def test_clock_in_after_clock_out_keeps_the_existing_rule(db):
    # One row per day: a later clock-in replaces the clock-in and leaves the clock-out, so a day clocked in after it was
    # clocked out counts nothing. The prompt now asks first; the rule itself is unchanged.
    timesheets.punch("Chris", "in", when=DAY)
    timesheets.punch("Chris", "out", when=DAY.replace(hour=15, minute=30))
    with pytest.raises(timesheets.PunchExists):
        timesheets.punch("Chris", "in", when=DAY.replace(hour=17, minute=0))
    res = timesheets.punch("Chris", "in", when=DAY.replace(hour=17, minute=0), confirm_overwrite=True)
    assert (res["clock_in"], res["clock_out"], res["duration"]) == ("2026-07-06T17:00:00", "2026-07-06T15:30:00", 0.0)


def test_a_clock_in_when_only_a_clock_out_exists_needs_no_confirmation(db):
    timesheets.punch("Chris", "out", when=DAY.replace(hour=15, minute=30))
    res = timesheets.punch("Chris", "in", when=DAY)
    assert res["clock_in"] == "2026-07-06T07:02:00"
    assert [r["replaced"] for r in _log()] == [0, 0]


def test_a_replace_gives_the_same_hours_as_the_single_punch(db):
    timesheets.punch("Chris", "in", when=DAY.replace(hour=8, minute=15))
    timesheets.punch("Chris", "out", when=DAY.replace(hour=16, minute=45))
    single = timesheets.load_week("Chris", date(2026, 7, 5))
    timesheets.punch("Emanuel", "in", when=DAY.replace(hour=8, minute=0))
    timesheets.punch("Emanuel", "in", when=DAY.replace(hour=8, minute=15), confirm_overwrite=True)
    timesheets.punch("Emanuel", "out", when=DAY.replace(hour=16, minute=10))
    timesheets.punch("Emanuel", "out", when=DAY.replace(hour=16, minute=45), confirm_overwrite=True)
    replaced = timesheets.load_week("Emanuel", date(2026, 7, 5))
    assert single["clocked_daily"] == replaced["clocked_daily"]
    assert single["clocked_total"] == replaced["clocked_total"]
    assert single["punches"]["mon"]["clock_in"] == replaced["punches"]["mon"]["clock_in"]
    conn = tdb.get_connection()
    try:
        assert conn.execute("SELECT COUNT(*) FROM clock_events WHERE employee = 'Emanuel'").fetchone()[0] == 1
    finally:
        conn.close()


def test_two_rapid_taps_the_second_is_refused(db):
    results, gate = [], threading.Barrier(5)

    def tap():
        gate.wait()
        try:
            timesheets.punch("Chris", "in")
            results.append("ok")
        except timesheets.PunchExists:
            results.append("exists")
        except Exception as e:  # noqa: BLE001
            results.append(f"{type(e).__name__}: {e}")

    ts = [threading.Thread(target=tap) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(results) == ["exists"] * 4 + ["ok"]
    assert len(_log()) == 1


# ── migration ───────────────────────────────────────────────────────────────

def test_an_existing_database_gets_the_table_and_init_is_idempotent(tmp_path):
    path = str(tmp_path / "old.db")
    tdb.init_db(path)
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE clock_punch_log")                 # a database from before this release
    conn.execute("INSERT INTO clock_events (id, employee, work_date, clock_in, updated_at) VALUES (1,'Chris','2026-07-06','2026-07-06T07:00:00','x')")
    conn.commit()
    conn.close()
    tdb.init_db(path)
    tdb.init_db(path)
    conn = sqlite3.connect(path)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(clock_punch_log)")]
    assert cols[:10] == ["id", "employee", "work_date", "action", "field", "old_value", "new_value", "replaced", "source", "actor"]
    assert "logged_at" in cols
    assert conn.execute("SELECT COUNT(*) FROM clock_events").fetchone()[0] == 1       # nothing else touched
    conn.close()


# ── routes ──────────────────────────────────────────────────────────────────

def test_self_punch_route_prompts_then_replaces(client):
    h = _hdr(client, "Chris", "8026")
    r = client.post("/api/timesheet/clock/self", json={"kind": "in"}, headers=h)
    assert r.status_code == 200
    first_in = r.json()["clock_in"]
    r = client.post("/api/timesheet/clock/self", json={"kind": "in"}, headers=h)
    assert r.status_code == 409, r.text
    d = r.json()["detail"]
    assert d["code"] == "punch_exists" and d["attempted"] == "in" and d["at"]
    assert d["existing"] == {"clock_in": first_in, "clock_out": None}
    assert "already clocked in" in d["message"]
    assert len(_log()) == 1
    r = client.post("/api/timesheet/clock/self", json={"kind": "in", "confirm_overwrite": True}, headers=h)
    assert r.status_code == 200
    assert len(_log()) == 2


def test_self_clock_out_route_prompts_too(client):
    h = _hdr(client, "Chris", "8026")
    assert client.post("/api/timesheet/clock/self", json={"kind": "out"}, headers=h).status_code == 200
    r = client.post("/api/timesheet/clock/self", json={"kind": "out"}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["attempted"] == "out"
    assert "already clocked out" in r.json()["detail"]["message"]
    assert client.post("/api/timesheet/clock/self", json={"kind": "out", "confirm_overwrite": True}, headers=h).status_code == 200


def test_pin_punch_route_prompts_then_replaces_with_source_pin(client):
    body = {"name": "Chris", "pin": "8026", "kind": "in"}
    assert client.post("/api/timesheet/clock", json=body).status_code == 200
    r = client.post("/api/timesheet/clock", json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "punch_exists"
    r = client.post("/api/timesheet/clock", json={**body, "confirm_overwrite": True})
    assert r.status_code == 200
    assert [x["source"] for x in _log()] == ["pin", "pin"]
    # a wrong PIN never learns about the existing punch
    bad = client.post("/api/timesheet/clock", json={**body, "pin": "0000", "confirm_overwrite": True})
    assert bad.status_code == 401


def test_confirm_flag_cannot_make_one_person_replace_anothers_punch(client):
    h_chris = _hdr(client, "Chris", "8026")
    client.post("/api/timesheet/clock/self", json={"kind": "in"}, headers=h_chris)
    h_em = _hdr(client, "Emanuel", "8018")
    r = client.post("/api/timesheet/clock/self", json={"kind": "in", "confirm_overwrite": True}, headers=h_em)
    assert r.status_code == 200
    assert [(x["employee"], x["replaced"]) for x in _log("Chris")] == [("Chris", 0)]       # Chris untouched


def test_supervisor_correction_does_not_prompt_and_is_recorded_as_an_edit(client):
    client.post("/api/timesheet/clock/self", json={"kind": "in"}, headers=_hdr(client, "Chris", "8026"))
    today = date.today().isoformat()
    h = _hdr(client, "Boss", "9999")
    r = client.put("/api/timesheet/clock/day", headers=h, json={"employee": "Chris", "work_date": today, "clock_in": "06:30", "clock_out": "15:00"})
    assert r.status_code == 200, r.text
    rows = _log("Chris", today)
    assert [(x["action"], x["field"], x["source"], x["actor"], x["replaced"]) for x in rows] == [
        ("in", "in", "self", "Chris", 1), ("edit", "in", "edit", "Boss", 0), ("edit", "out", "edit", "Boss", 0)]
    assert rows[1]["old_value"] and rows[1]["new_value"].endswith("06:30:00")
    assert rows[2]["old_value"] is None
    # an edit that changes nothing leaves no record
    client.put("/api/timesheet/clock/day", headers=h, json={"employee": "Chris", "work_date": today, "clock_in": "06:30", "clock_out": "15:00"})
    assert len(_log("Chris", today)) == 3
    row = [r for r in client.get("/api/timesheet/clock/log", headers=h).json()["rows"] if r["employee"] == "Chris"][0]
    assert row["edited"] is True and row["replaced"] is True


def test_history_endpoint_is_newest_last_with_the_effective_value(client):
    h = _hdr(client, "Chris", "8026")
    client.post("/api/timesheet/clock/self", json={"kind": "in"}, headers=h)
    client.post("/api/timesheet/clock/self", json={"kind": "in", "confirm_overwrite": True}, headers=h)
    today = date.today().isoformat()
    r = client.get("/api/timesheet/clock/history", params={"date": today}, headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["employee"] == "Chris" and d["date"] == today
    assert [x["replaced"] for x in d["records"]] == [True, False]
    assert d["records"][1]["id"] > d["records"][0]["id"]
    assert d["effective"]["clock_in"] == d["records"][1]["new_value"]
    assert {"action", "field", "old_value", "new_value", "source", "actor", "logged_at"} <= set(d["records"][0])


def test_history_permissions(client):
    client.post("/api/timesheet/clock/self", json={"kind": "in"}, headers=_hdr(client, "Chris", "8026"))
    today = date.today().isoformat()
    worker = client.get("/api/timesheet/clock/history", params={"employee": "Chris", "date": today}, headers=_hdr(client, "Emanuel", "8018"))
    assert worker.status_code == 403
    for who, pin in (("Sam", "1111"), ("Boss", "9999")):
        ok = client.get("/api/timesheet/clock/history", params={"employee": "Chris", "date": today}, headers=_hdr(client, who, pin))
        assert ok.status_code == 200 and len(ok.json()["records"]) == 1
    assert client.get("/api/timesheet/clock/history", params={"date": today}).status_code == 401
    bad = client.get("/api/timesheet/clock/history", params={"date": "nope"}, headers=_hdr(client, "Chris", "8026"))
    assert bad.status_code == 400


def test_clock_logs_flag_days_with_more_than_one_record(client):
    h = _hdr(client, "Chris", "8026")
    client.post("/api/timesheet/clock/self", json={"kind": "in"}, headers=h)
    mine = client.get("/api/timesheet/clock/mine", headers=h).json()["rows"][0]
    assert mine["punches"] == 1 and mine["replaced"] is False
    client.post("/api/timesheet/clock/self", json={"kind": "in", "confirm_overwrite": True}, headers=h)
    mine = client.get("/api/timesheet/clock/mine", headers=h).json()["rows"][0]
    assert mine["punches"] == 2 and mine["replaced"] is True
    log = client.get("/api/timesheet/clock/log", headers=_hdr(client, "Sam", "1111")).json()
    row = [r for r in log["rows"] if r["employee"] == "Chris"][0]
    assert row["punches"] == 2 and row["replaced"] is True
    none_row = [r for r in log["rows"] if r["employee"] == "Emanuel"]
    assert all(r.get("punches", 0) == 0 for r in none_row)


# ── page guards ─────────────────────────────────────────────────────────────

def test_timesheet_page_has_the_confirm_dialog_and_history_panel():
    html = TEMPLATE.read_text(encoding="utf-8")
    for needle in ('id="punchExistsModal"', 'id="peTitle"', 'id="peMessage"', 'id="peKeep"', 'id="peReplace"',
                   'id="punchHistoryModal"', 'id="phList"', 'id="phClose"', "punch_exists", "confirm_overwrite",
                   "/clock/history", "openPunchHistory", 'Keep '):
        assert needle in html, needle
