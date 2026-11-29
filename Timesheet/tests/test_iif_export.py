"""
QuickBooks .IIF export, offered beside every timesheet CSV export.

The writer (Timesheet/iif.py) is a pure function, tested directly: header lines,
tab separation, CRLF endings, decimal durations, M/D/YYYY dates, ordering. The
routes are tested through the real app for the same filters and permissions as
GET /api/timesheet/export.csv.

The exact column set must still be confirmed by importing one generated file
into the client's QuickBooks - these tests pin OUR layout, not QuickBooks'.
"""
import sys
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from Timesheet import auth, db as tdb, iif, weeks  # noqa: E402

NOW = 1_700_000_000          # a fixed "unix time" so the output is reproducible
TODAY = date(2026, 7, 8)

DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def _entry(employee="Chris", week="2026-07-05", job="Maple Street Project", item="Cutting", notes="", **hours):
    row = {"employee": employee, "week_start": week, "job": job, "service_item": item, "notes": notes}
    for d in DAYS:
        row[d] = hours.get(d, 0)
    return row


def _lines(text):
    assert text.endswith("\r\n")
    return text[:-2].split("\r\n")


def _build(entries, jobs=None):
    return iif.build_iif(entries, jobs or {}, today=TODAY, now=NOW)


# ── writer ─────────────────────────────────────────────────────────────────

def test_header_lines_are_exact():
    lines = _lines(_build([]))
    assert lines == [
        "!HDR\tPROD\tVER\tREL\tIIFVER\tDATE\tTIME\tACCNTNT\tACCNTNTSPLITTIME\t\t",
        f"HDR\tQuickBooks Pro\tVersion 20.0D\tRelease R1\t1\t7/8/2026\t{NOW}\tN\t0\t\t",
        "!TIMEACT\tDATE\tJOB\tEMP\tITEM\tPITEM\tDURATION\tPROJ\tNOTE\tXFERTOPAYROLL\tBILLINGSTATUS",
    ]


def test_empty_export_is_valid_headers_only():
    text = _build([])
    assert len(_lines(text)) == 3
    assert "\n" not in text.replace("\r\n", "")


def test_line_endings_are_crlf_and_no_bare_newlines():
    text = _build([_entry(mon=8)])
    assert text.count("\r\n") == text.count("\n") == 4
    assert "\r" not in text.replace("\r\n", "")


def test_one_timeact_line_per_day_with_hours():
    lines = _lines(_build([_entry(mon=8, wed=7.5)]))
    acts = [l for l in lines if l.startswith("TIMEACT")]
    assert acts == [
        "TIMEACT\t7/6/2026\tMaple Street Project\tChris\tCutting\tHourly\t8\t\t\tN\t0",
        "TIMEACT\t7/8/2026\tMaple Street Project\tChris\tCutting\tHourly\t7.5\t\t\tN\t0",
    ]
    for a in acts:
        assert len(a.split("\t")) == 11


@pytest.mark.parametrize("hours, expected", [
    (0.25, "0.25"), (8, "8"), (7.5, "7.5"), (0.5, "0.5"), (1.1, "1.1"),
    (10.75, "10.75"), (2 / 3, "0.67"), (7.999, "8"), (0.01, "0.01"), (12.5, "12.5"),
])
def test_duration_is_plain_decimal_hours_rounded_to_two_places(hours, expected):
    assert iif.duration(hours) == expected


def test_zero_and_blank_hours_are_skipped():
    entry = _entry(mon=0, tue=None, wed="", thu=0.0)
    assert [l for l in _lines(_build([entry])) if l.startswith("TIMEACT")] == []
    # a sliver that rounds to zero at two decimals is skipped too
    assert [l for l in _lines(_build([_entry(mon=0.004)])) if l.startswith("TIMEACT")] == []


def test_dates_are_m_d_yyyy_without_padding_and_follow_the_day_column():
    entry = _entry(week="2026-12-27", sun=1, sat=2)          # Sunday 12/27 .. Saturday 1/2
    acts = [l.split("\t")[1] for l in _lines(_build([entry])) if l.startswith("TIMEACT")]
    assert acts == ["12/27/2026", "1/2/2027"]


def test_tabs_and_newlines_in_values_become_spaces():
    entry = _entry(employee="Chris\tL", job="Job\tOne", item="Cut\nting",
                   notes="line one\r\nline\ttwo\nthree", mon=1)
    act = [l for l in _lines(_build([entry])) if l.startswith("TIMEACT")][0]
    cells = act.split("\t")
    assert len(cells) == 11
    assert cells[2] == "Job One" and cells[3] == "Chris L" and cells[4] == "Cut ting"
    assert cells[8] == "line one line two three"


def test_values_with_a_comma_or_quote_are_quoted_quickbooks_style():
    entry = _entry(job='Bob "The" Job, Inc.', notes='said "hi", left', mon=1)
    act = [l for l in _lines(_build([entry])) if l.startswith("TIMEACT")][0]
    cells = act.split("\t")
    assert cells[2] == '"Bob ""The"" Job, Inc."' and cells[8] == '"said ""hi"", left"'
    assert cells[3] == "Chris"                      # nothing to quote: left bare


def test_job_is_the_quickbooks_customer_job_when_known():
    jobs = {iif.job_key("Maple Street Project"): "Alamo Glass:Maple Street Project"}
    acts = [l.split("\t") for l in _lines(_build([_entry(mon=1), _entry(job="Unknown Job", mon=1)], jobs))
            if l.startswith("TIMEACT")]
    by_item = {a[2] for a in acts}
    assert by_item == {"Alamo Glass:Maple Street Project", "Unknown Job"}     # unknown falls back to what the CSV shows


def test_job_lookup_ignores_case_and_spacing():
    jobs = {iif.job_key("Maple Street Project"): "Alamo Glass:Maple Street Project"}
    act = [l for l in _lines(_build([_entry(job="  maple  street PROJECT ", mon=1)], jobs)) if l.startswith("TIMEACT")][0]
    assert act.split("\t")[2] == "Alamo Glass:Maple Street Project"


def test_sorted_by_date_then_employee_then_job():
    entries = [
        _entry(employee="Zed", job="A", tue=1),
        _entry(employee="amy", job="B", tue=1),
        _entry(employee="amy", job="A", tue=1),
        _entry(employee="Zed", job="A", mon=1),
        _entry(employee="Bob", week="2026-06-28", job="A", sat=1),     # 7/4/2026, earlier than all of the above
    ]
    acts = [l.split("\t") for l in _lines(_build(entries)) if l.startswith("TIMEACT")]
    assert [(a[1], a[3], a[2]) for a in acts] == [
        ("7/4/2026", "Bob", "A"),
        ("7/6/2026", "Zed", "A"),
        ("7/7/2026", "amy", "A"),
        ("7/7/2026", "amy", "B"),
        ("7/7/2026", "Zed", "A"),
    ]


def test_payroll_item_is_hourly_project_is_blank_and_flags_fixed():
    act = [l for l in _lines(_build([_entry(mon=1)])) if l.startswith("TIMEACT")][0].split("\t")
    assert act[5] == "Hourly" and act[7] == "" and act[9] == "N" and act[10] == "0"    # unknown job: BILLINGSTATUS 0


def test_filename_matches_the_csv_naming():
    assert iif.filename(date(2026, 7, 5), date(2026, 7, 5), False, []) == \
        f"timesheets-week-{weeks.week_number(date(2026, 7, 5))}-2026-07-05.iif"
    assert iif.filename(date(2026, 6, 21), date(2026, 7, 5), True, ["Chris L", "Hugo"]) == \
        "timesheets-2026-06-21_2026-07-05_ChrisL-Hugo.iif"


# ── date_from / date_to clipping ────────────────────────────────────────────

def _dates(text):
    return [l.split("\t")[1] for l in _lines(text) if l.startswith("TIMEACT")]


_FULL_WEEK = dict(sun=1, mon=1, tue=1, wed=1, thu=1, fri=1, sat=1)      # week of Sun 2026-07-05


def test_no_bounds_writes_every_day_unchanged():
    base = _dates(_build([_entry(**_FULL_WEEK)]))
    assert len(base) == 7
    assert _dates(iif.build_iif([_entry(**_FULL_WEEK)], today=TODAY, now=NOW, date_from=None, date_to=None)) == base


def test_days_after_date_to_are_dropped_and_the_bound_is_inclusive():
    text = iif.build_iif([_entry(**_FULL_WEEK)], today=TODAY, now=NOW, date_to=date(2026, 7, 8))
    assert _dates(text) == ["7/5/2026", "7/6/2026", "7/7/2026", "7/8/2026"]


def test_days_before_date_from_are_dropped_and_the_bound_is_inclusive():
    text = iif.build_iif([_entry(**_FULL_WEEK)], today=TODAY, now=NOW, date_from=date(2026, 7, 8))
    assert _dates(text) == ["7/8/2026", "7/9/2026", "7/10/2026", "7/11/2026"]


def test_range_starting_on_a_wednesday_of_a_sunday_start_week():
    text = iif.build_iif([_entry(**_FULL_WEEK)], today=TODAY, now=NOW,
                         date_from=date(2026, 7, 8), date_to=date(2026, 7, 9))
    assert _dates(text) == ["7/8/2026", "7/9/2026"]


def test_a_week_wholly_outside_the_range_writes_nothing():
    text = iif.build_iif([_entry(week="2026-11-15", tue=4)], today=TODAY, now=NOW, date_to=date(2026, 11, 15))
    assert _dates(text) == []


# ── routes (real app, throwaway database) ───────────────────────────────────

@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)
    conn = tdb.get_connection(path)
    with conn:
        for emp_id, name, role, active in (
            ("CL", "Chris", "employee", 1), ("EI", "Evan", "employee", 1),
            ("AC", "Anna", "accountant", 1), ("OF", "Olga", "accountant", 0),
        ):
            conn.execute("INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES (?,?,?,?,?)",
                         (emp_id, name, auth.hash_secret("1234"), role, active))
        conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES "
                     "(1, 'Alamo Glass', 'Maple Street Project', 'Alamo Glass:Maple Street Project', 'FAB', 1)")

        def add(eid, emp, wk, job, **hours):
            vals = [hours.get(d, 0) for d in DAYS]
            ws = date.fromisoformat(wk)
            conn.execute(
                "INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, "
                "week_start, week_no, year, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (eid, emp, job, "Cutting", "n", *vals, sum(vals), wk, weeks.week_number(ws), ws.year, "",
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"))

        add("a1", "Chris", "2026-07-05", "Maple Street Project", mon=8, tue=7.5)
        add("a2", "Evan", "2026-07-05", "Maple Street Project", mon=4)
        add("a3", "Chris", "2026-06-28", "Maple Street Project", fri=2)
    conn.close()
    return path


@pytest.fixture()
def client(db):
    from Timesheet.routes import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _hdr(name, role="employee"):
    return {"Authorization": f"Bearer {auth.make_token(name, role)}"}


def _acts(text):
    return [l.split("\t") for l in text.split("\r\n") if l.startswith("TIMEACT\t")]


def test_route_returns_a_text_attachment_for_a_filtered_week(client):
    r = client.get("/api/timesheet/export.iif?week=2026-07-05", headers=_hdr("Anna", "employee"))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert r.headers["content-disposition"] == \
        f'attachment; filename="timesheets-week-{weeks.week_number(date(2026, 7, 5))}-2026-07-05.iif"'
    assert not r.content.startswith(b"\xef\xbb\xbf")
    acts = _acts(r.text)
    assert [(a[1], a[3], a[2], a[6]) for a in acts] == [
        ("7/6/2026", "Chris", "Alamo Glass:Maple Street Project", "8"),
        ("7/6/2026", "Evan", "Alamo Glass:Maple Street Project", "4"),
        ("7/7/2026", "Chris", "Alamo Glass:Maple Street Project", "7.5"),
    ]


def test_load_job_map_drops_the_space_after_the_colon(db):
    conn = tdb.get_connection(db)
    with conn:
        conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES "
                     "(2, 'D&M', 'Overhead', 'D&M Fabrications, Inc.: Overhead', 'OVHD', 1)")
    try:
        m = iif.load_job_map(conn)
    finally:
        conn.close()
    assert m[iif.job_key("Overhead")] == "D&M Fabrications, Inc.:Overhead"
    assert m[iif.job_key("Maple Street Project")] == "Alamo Glass:Maple Street Project"


def test_route_employee_filter_and_range(client):
    r = client.get("/api/timesheet/export.iif?from=2026-06-28&to=2026-07-11&employee=Chris",
                   headers=_hdr("Anna", "employee"))
    assert [a[1] for a in _acts(r.text)] == ["7/3/2026", "7/6/2026", "7/7/2026"]
    assert r.headers["content-disposition"].endswith('timesheets-2026-06-28_2026-07-05_Chris.iif"')


def _add_timeoff(db, wk, **hours):
    conn = tdb.get_connection(db)
    with conn:
        vals = [hours.get(d, 0) for d in DAYS]
        ws = date.fromisoformat(wk)
        conn.execute(
            "INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, "
            "week_start, week_no, year, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("to-" + wk, "Chris", "Time Off", "Unpaid Leave", "", *vals, sum(vals), wk, weeks.week_number(ws), ws.year,
             "approved", "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
    conn.close()


def test_route_custom_range_does_not_leak_days_after_the_end_date(client, db):
    """The owner's real export: a range ending 11/15 held a future time-off day dated 11/17."""
    _add_timeoff(db, "2026-11-15", tue=4)
    r = client.get("/api/timesheet/export.iif?from=2026-06-28&to=2026-11-15&employee=Chris", headers=_hdr("Anna"))
    assert "11/17/2026" not in r.text
    r = client.get("/api/timesheet/export.iif?from=2026-06-28&to=2026-11-17&employee=Chris", headers=_hdr("Anna"))
    assert "11/17/2026" in r.text


def test_route_custom_range_starting_mid_week_drops_earlier_days(client):
    r = client.get("/api/timesheet/export.iif?from=2026-07-07&to=2026-07-11&employee=Chris", headers=_hdr("Anna"))
    assert [a[1] for a in _acts(r.text)] == ["7/7/2026"]          # Fri 7/3 and Mon 7/6 are before the range


def test_route_single_week_export_is_unchanged(client, db):
    _add_timeoff(db, "2026-11-15", tue=4)
    r = client.get("/api/timesheet/export.iif?week=2026-11-15&employee=Chris", headers=_hdr("Anna"))
    assert [a[1] for a in _acts(r.text)] == ["11/17/2026"]


def test_route_matches_the_csv_rows(client):
    q = "?from=2026-06-28&to=2026-07-11&employee=__all__"
    csv_total = sum(float(l.split(",")[-2] or 0) for l in client.get("/api/timesheet/export.csv" + q,
                    headers=_hdr("Anna")).text.splitlines()[1:])
    total = sum(float(a[6]) for a in _acts(client.get("/api/timesheet/export.iif" + q, headers=_hdr("Anna")).text))
    assert total == pytest.approx(csv_total)


def test_route_empty_range_is_headers_only_not_404(client):
    r = client.get("/api/timesheet/export.iif?week=2030-01-06", headers=_hdr("Anna"))
    assert r.status_code == 200
    assert len(r.text.split("\r\n")) == 4 and r.text.startswith("!HDR\t")
    assert _acts(r.text) == []


def test_route_token_in_query_string_works_like_csv(client):
    token = auth.make_token("Anna", "employee")
    assert client.get(f"/api/timesheet/export.iif?week=2026-07-05&token={token}").status_code == 200


def test_route_requires_sign_in(client):
    assert client.get("/api/timesheet/export.iif?week=2026-07-05").status_code == 401
    assert client.get("/api/timesheet/export.iif?week=2026-07-05",
                      headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_route_refuses_a_deactivated_account(client):
    assert client.get("/api/timesheet/export.iif?week=2026-07-05", headers=_hdr("Olga")).status_code == 401


def test_route_non_elevated_worker_only_gets_their_own_lines(client):
    """Same rule as the CSV: a plain employee asking for everyone is narrowed to themselves."""
    r = client.get("/api/timesheet/export.iif?week=2026-07-05&employee=__all__", headers=_hdr("Evan"))
    assert r.status_code == 200
    assert {a[3] for a in _acts(r.text)} == {"Evan"}
    r = client.get("/api/timesheet/export.iif?week=2026-07-05&employee=Chris", headers=_hdr("Evan"))
    assert {a[3] for a in _acts(r.text)} == {"Evan"}


# ── the export menu on the Timesheet page ──────────────────────────────────

TEMPLATE = REPO_ROOT / "Timesheet" / "templates" / "timesheet.html"
PACKED = REPO_ROOT / "deploy" / "installer" / "module-src" / "resources" / "templates" / "timesheet.html"


@pytest.fixture(scope="module")
def page() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def test_export_menu_has_the_format_control_and_keeps_every_csv_id(page):
    # Deliberately changed (twice): the CSV|IIF toggle became one format row (CSV | Excel | PDF | IIF) above a single set of scope entries.
    for ident in ("exportWrap", "btnExportMenu", "exportDropdown", "rangeExportModal", "expFrom", "expTo", "expWho", "btnRangeExportSubmit",
                  "optWeekAll", "optWeekOne", "optCustom", "fmtCsv", "fmtXlsx", "fmtPdf", "fmtIif", "expFormat"):
        assert page.count(f'id="{ident}"') == 1, ident


def test_export_url_follows_the_chosen_format_and_defaults_to_csv(page):
    assert 'fmt = "csv"' in page
    assert '"/export." + (fmt === "iif" ? "iif" : "csv")' in page
    assert 'value="iif"' in page and 'value="csv"' in page
    assert "triggerExport(params, $(\"#expFormat\")" in page


def test_packaged_page_is_the_same_file():
    if PACKED.exists():
        assert PACKED.read_bytes() == TEMPLATE.read_bytes()


def test_route_names_employees_from_their_contact_and_warns_about_the_rest(client, db, monkeypatch):
    """Evan's contact has First/Middle/Last, so the file says 'Evan H Irwin'; Chris's contact has only a first name, so he is
    written as stored and named in the X-IIF-Warnings header. Every line carries the Hourly payroll item."""
    import types
    from Timesheet import routes

    conn = tdb.get_connection()
    for name, cid in (("Chris", 5074), ("Evan", 4438)):
        if conn.execute("UPDATE employees SET contact_id = ? WHERE name = ?", (cid, name)).rowcount == 0:
            conn.execute("INSERT INTO employees (emp_id, name, role, active, pin_hash, pin, contact_id) VALUES (?,?,?,?,?,?,?)",
                         ("T" + name, name, "employee", 1, "x", "", cid))
    conn.commit()
    conn.close()
    book = {4438: {"first_name": "Evan", "middle_name": "H", "last_name": "Irwin"},
            5074: {"first_name": "Chris", "middle_name": None, "last_name": None}}
    real = routes._hub_module
    fake = types.SimpleNamespace(mirror_store=lambda: types.SimpleNamespace(get_contact=book.get))
    monkeypatch.setattr(routes, "_hub_module", lambda n: fake if n == "mirror.store" else real(n))
    r = client.get("/api/timesheet/export.iif?week=2026-07-05", headers=_hdr("Anna", "employee"))
    assert r.status_code == 200
    acts = _acts(r.text)
    assert {a[3] for a in acts} == {"Evan H Irwin", "Chris"}
    assert all(a[5] == "Hourly" for a in acts)
    assert "Chris" in r.headers["x-iif-warnings"] and "Evan" not in r.headers["x-iif-warnings"]
    monkeypatch.setenv("IIF_EMPLOYEE_NAMES", "Chris=Christopher J Lawson")
    r = client.get("/api/timesheet/export.iif?week=2026-07-05", headers=_hdr("Anna", "employee"))
    assert {a[3] for a in _acts(r.text)} == {"Evan H Irwin", "Christopher J Lawson"}
    assert "x-iif-warnings" not in r.headers
