"""Hours per worker per month: a week that straddles two months is split by the day each hour falls on."""
from Timesheet import db as tdb, reports


def _conn(tmp_path, monkeypatch):
    path = str(tmp_path / "t.db")
    tdb.init_db(path)
    return tdb.get_connection(path)


def _add(conn, emp, week_start, **days):
    cols = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
    vals = [days.get(c, 0) for c in cols]
    conn.execute("INSERT INTO entries (employee, week_start, week_no, year, job, service_item, notes, status, "
                 "sun, mon, tue, wed, thu, fri, sat, total, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (emp, week_start, 1, int(week_start[:4]), "J", "S", "", "draft", *vals, sum(vals), "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
    conn.commit()


def test_a_week_across_a_month_end_is_split_by_day(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    _add(conn, "Ann", "2026-03-29", sun=8, mon=8, tue=8, wed=8, thu=8)   # Sun 29 Mar .. Thu 2 Apr
    out = reports.monthly_hours(2026, conn=conn)
    row = out["rows"][0]
    assert row["employee"] == "Ann" and row["months"][2] == 24 and row["months"][3] == 16 and row["total"] == 40
    assert out["totals"][2] == 24 and out["total"] == 40 and 2026 in out["years"]


def test_a_week_across_new_year_counts_each_year_once(tmp_path, monkeypatch):
    conn = _conn(tmp_path, monkeypatch)
    _add(conn, "Ann", "2025-12-28", sun=1, mon=1, tue=1, wed=1, thu=1, fri=1, sat=1)   # 28 Dec .. 3 Jan
    assert reports.monthly_hours(2025, conn=conn)["total"] == 4
    assert reports.monthly_hours(2026, conn=conn)["total"] == 3
