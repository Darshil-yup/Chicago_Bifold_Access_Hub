"""Timesheet feedback from the client: arrow keys, future-week time off, bigger clock link, job hours for workers."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import timeoff_testkit as kit
from main import app
from Timesheet import auth, db as tdb, reports, weeks

client = TestClient(app)
ROOT = Path(__file__).resolve().parent.parent
TS = (ROOT / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
LOGIN = (ROOT / "access-hub" / "templates" / "unified_login.html").read_text(encoding="utf-8")
JOB, OTHER = "ZZ Budget Job", "ZZ No Panels"


def test_the_grid_has_arrow_key_navigation_that_keeps_the_cursor_after_the_redraw():
    assert "function gridArrowKeys" in TS and '$("#grid").addEventListener("keydown", gridArrowKeys)' in TS
    for key in ("ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"):
        assert key in TS
    assert "state.focusAfterRender" in TS and 'data-r' in TS and '"data-c"' in TS
    # a text box only hands the cursor over at the end of its text, so typing still works
    assert "selectionStart === 0" in TS and "selectionEnd === t.value.length" in TS


def test_a_blank_row_is_added_when_the_last_row_is_filled():
    assert "function growIfLast" in TS and "growIfLast(row)" in TS


def test_everyone_can_look_ahead_to_ask_for_time_off_on_a_future_date():
    assert "function isFutureWeek" in TS
    assert 'shiftISO(state.ref.current_week, 7 * 52)' in TS                    # the next-week arrow is no longer admin-only
    assert "Future week: you can ask for PTO or Unpaid time off here" in TS
    assert 'const FUTURE_TIME_OFF = ["p.t.o.", "unpaid"]' in TS                # only these two service items for a week not started
    assert 'toLowerCase() !== "time off") continue' in TS                       # only Time Off can be picked in a future week


def test_the_login_page_has_a_sign_in_and_clock_in_out_toggle_with_the_clock_form_on_it():
    for needle in ('id="modeToggle"', 'data-mode="signin"', 'data-mode="clock"', "Clock in / out</button>",
                   'id="ckName"', 'id="ckPin"', 'id="ckNoLunch"', 'id="ckIn"', 'id="ckOut"', "/api/timesheet/clock", "/api/timesheet/reference"):
        assert needle in LOGIN, needle
    assert 'data-mode="in"' not in LOGIN and 'data-mode="out"' not in LOGIN                          # two choices, not three
    assert 'action="/login"' in LOGIN and 'name="username"' in LOGIN and 'name="password"' in LOGIN      # sign in is unchanged
    assert "clock-shortcut" not in LOGIN and "Nothing stays signed in" not in LOGIN                     # the floating pill and the note are gone
    assert "prefers-reduced-motion" in LOGIN and "no_lunch" in LOGIN


def test_the_pto_cards_use_the_wording_the_client_marked_up():
    for needle in ('"For every " + Number(data.policy.pto_base).toLocaleString("en-US") + " hours worked in " + data.year', '"Used in " + data.year', "Carried Forward + Earned ",
                   '"Carried Forward + Earned"', '"Used in " + hol.year'):
        assert needle in TS, needle
    assert "1 hour of PTO per 200 hours worked" not in TS and "Taken so far this year" not in TS


def test_the_week_page_has_the_signoff_bar_and_the_approvals_and_my_job_hours_tabs():
    for needle in ('id="signoffBar"', 'data-tab="approvals"', 'data-tab="myjobs"', "function renderSignoff", "function loadApprovals",
                   "function loadMyJobs", "Submit week", "Press again to submit"):
        assert needle in TS, needle
    for gone in ("Return…", 'soAct("withdraw")', 'soAct("approve")'):
        assert gone not in TS, gone
    for needle in ('data-tab="toreq"', "function loadToReq", "function openTimeOffEdit", 'id="toEditModal"', "Paid holiday hours"):
        assert needle in TS, needle


@pytest.fixture
def jobs():
    kit.use_tracker_backend()
    for i, (n, r) in enumerate((("Wendy Worker", "employee"), ("Sam Supervisor", "supervisor"), ("Olive Other", "employee"))):
        kit.add_login(n, role=r, emp_id=f"JB{i}")
    c = tdb.get_connection()
    wk = weeks.week_start(__import__("datetime").date.today()).isoformat()
    with c:
        for name in (JOB, OTHER):
            c.execute("DELETE FROM projects WHERE job_name = ?", (name,))
        c.execute("INSERT INTO projects (sq, priority, customer, job_name, status, panel_count) VALUES (9001, 9, 'ZZ', ?, 'Released', 10)", (JOB,))
        c.execute("INSERT INTO projects (sq, priority, customer, job_name, status, panel_count) VALUES (9002, 1, 'ZZ', ?, 'Released', NULL)", (OTHER,))
        c.execute("DELETE FROM entries WHERE job IN (?, ?)", (JOB, OTHER))
        for i, (emp, job, hrs) in enumerate((("Wendy Worker", JOB, 30), ("Olive Other", JOB, 45), ("Wendy Worker", OTHER, 5))):
            c.execute("INSERT INTO entries (id,employee,job,service_item,notes,sun,mon,tue,wed,thu,fri,sat,total,week_start,week_no,year,status,created_at,updated_at) "
                      "VALUES (?,?,?,?,'',0,?,0,0,0,0,0,?,?,1,2026,'','x','x')", (f"jb{i}", emp, job, "Cutting", hrs, hrs, wk))
    c.close()
    yield
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE emp_id LIKE 'JB%'")
        c.execute("DELETE FROM entries WHERE job IN (?, ?)", (JOB, OTHER))
        c.execute("DELETE FROM projects WHERE job_name IN (?, ?)", (JOB, OTHER))
    c.close()
    kit.release()


def _h(name, role="employee"):
    return {"Authorization": "Bearer " + auth.make_token(name, role)}


def test_a_worker_sees_their_jobs_with_the_allotted_hours_and_a_colour(jobs):
    rows = {r["job_name"]: r for r in reports.my_job_hours("Wendy Worker")}
    j = rows[JOB]
    assert j["my_hours"] == 30 and j["used_hours"] == 75 and j["allotted_hours"] == 70 and j["state"] == "red"      # 75 of 70 h: over
    assert j["ratio"] == pytest.approx(75 / 70, abs=1e-3) and j["my_share"] == pytest.approx(30 / 75, abs=1e-3)
    assert rows[OTHER]["allotted_hours"] is None and rows[OTHER]["state"] is None                                    # no panels: hours only
    assert "Time Off" not in rows


def test_the_colour_goes_from_green_to_amber_to_red(jobs):
    def state(used):
        c = tdb.get_connection()
        with c:
            c.execute("UPDATE entries SET total = ?, mon = ? WHERE id = 'jb1'", (used, used))
        c.close()
        return {r["job_name"]: r for r in reports.my_job_hours("Wendy Worker")}[JOB]["state"]
    assert state(10) == "green"            # 40 of 70
    assert state(30) == "amber"            # 60 of 70 = 86%
    assert state(45) == "red"


def test_the_endpoint_shows_a_worker_only_their_own_jobs_and_a_supervisor_anyones(jobs):
    own = client.get("/api/timesheet/reports/my-job-hours", headers=_h("Wendy Worker")).json()
    assert own["employee"] == "Wendy Worker" and {r["job_name"] for r in own["rows"]} >= {JOB}
    assert client.get("/api/timesheet/reports/my-job-hours?employee=Olive Other", headers=_h("Wendy Worker")).status_code == 403
    sup = client.get("/api/timesheet/reports/my-job-hours?employee=Olive Other", headers=_h("Sam Supervisor")).json()
    assert sup["employee"] == "Olive Other" and sup["rows"][0]["my_hours"] == 45
    assert client.get("/api/timesheet/reports/job-hours", headers=_h("Wendy Worker")).status_code == 403
    assert client.get(f"/api/timesheet/reports/job-employee-hours?job={JOB}", headers=_h("Sam Supervisor")).status_code == 200


# ── clock log: everyone's clock-in / clock-out for a day, for the roles the admin gives it to ──

def test_supervisor_and_up_see_everyones_clock_times_for_a_day_and_a_worker_does_not(jobs):
    from datetime import date
    today = date.today().isoformat()
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events WHERE work_date = ?", (today,))
        c.execute("INSERT INTO clock_events (id, employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) VALUES (9001,'Wendy Worker',?,?,?,0,7.5,'x')",
                  (today, today + "T07:00:00", today + "T15:00:00"))
        c.execute("INSERT INTO clock_events (id, employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) VALUES (9002,'Olive Other',?,?,NULL,0,NULL,'x')",
                  (today, today + "T07:30:00"))
    c.close()
    r = client.get(f"/api/timesheet/clock/daily?date={today}", headers=_h("Sam Supervisor"))
    assert r.status_code == 200
    rows = {x["employee"]: x for x in r.json()["rows"]}
    assert rows["Wendy Worker"]["state"] == "out" and rows["Wendy Worker"]["hours"] == 7.5 and rows["Wendy Worker"]["clock_in"].endswith("07:00:00")
    assert rows["Olive Other"]["state"] == "in" and rows["Olive Other"]["clock_out"] is None
    assert rows["Sam Supervisor"]["state"] == "none"                                   # on the roster, no punch
    assert [x["state"] for x in r.json()["rows"]][:2] == ["in", "out"]                 # who is in the building comes first
    assert client.get("/api/timesheet/clock/daily", headers=_h("Wendy Worker")).status_code == 403
    assert client.get("/api/timesheet/clock/daily?date=nope", headers=_h("Sam Supervisor")).status_code == 400
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events WHERE id IN (9001, 9002)")
    c.close()


def test_the_clock_log_tab_is_in_the_page_for_the_roles_that_may_see_it():
    assert 'data-tab="clocklog"' in TS and "function loadClockLog" in TS and "/clock/daily" in TS
    assert 'data-tab="clocklog" aria-selected="false" data-admin="1"' in TS           # shown only to supervisor and up


def test_a_date_box_opens_its_calendar_when_the_date_is_clicked_and_not_only_the_icon():
    dash = (ROOT / "access-hub" / "templates" / "dashboard.html").read_text(encoding="utf-8")
    for page in (TS, dash):
        assert 't.type === "date" && typeof t.showPicker === "function"' in page


def test_the_workers_pto_page_colours_balances_green_and_red():
    assert 'tone(left, true)' in TS and 'sickTone(data.sick.remaining)' in TS and '.pto-tile .v.good' in TS     # sick leave: red < 5, yellow < 12, green
    assert "ptoTone(left, true)" in (ROOT / "access-hub" / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert "My weekly hours" in TS


def test_the_timesheet_has_a_guided_tour_with_previous_next_skip_and_close():
    for needle in ('id="btnTour"', "Tutorial", "const TOUR_STEPS", "function startTour", "function maybeStartTour", "tour-card", "tour-spot",
                   'text: "Previous"', 'last ? "Done" : "Next"', 'text: "Skip tour"', 'title: "Close"', 'e.key === "Escape"', "cbf_ts_tour_"):
        assert needle in TS, needle
    # the steps for supervisors and above are kept out of a worker's tour
    assert "viewer: true" in TS and "!s0.viewer || viewer" in TS


def test_the_header_has_one_account_circle_with_initials_and_the_menu_items_inside_it():
    for needle in ('id="userMenuBtn"', 'class="avatar"', "function initialsOf", 'id="userMenu"', 'id="btnTour"', 'id="btnTheme"', 'id="btnChangePin"',
                   'id="btnAdmin"', 'id="btnSignOut"', "Tutorial</button>", "hubTheme", ':root[data-theme="dark"]', "function toggleUserMenu"):
        assert needle in TS, needle
    menu = TS[TS.index('id="userMenu"'):TS.index('id="userMenu"') + 3000]
    for inside in ('id="btnTour"', 'id="btnTheme"', 'id="btnChangePin"', 'id="btnAdmin"', 'id="btnSignOut"'):
        assert inside in menu, inside                       # all of them sit inside the account menu
    top = TS[TS.index('<div class="appbar">'):TS.index('id="userMenuWrap"')]
    assert "Sign out" not in top and "Change PIN" not in top and "How to use" not in TS


def test_deleting_the_last_line_and_saving_clears_the_week(jobs):
    """Found in the click-through: saving an empty sheet left the old line in place (`id NOT IN (NULL)` deletes nothing)."""
    from Timesheet import timesheets
    wk = weeks.week_start(__import__("datetime").date.today())
    c = tdb.get_connection()
    assert c.execute("SELECT COUNT(*) FROM entries WHERE employee = 'Wendy Worker' AND job = ?", (JOB,)).fetchone()[0] == 1
    c.close()
    timesheets.save_week("Wendy Worker", wk, [])
    c = tdb.get_connection()
    left = c.execute("SELECT COUNT(*) FROM entries WHERE employee = 'Wendy Worker' AND week_start = ?", (wk.isoformat(),)).fetchone()[0]
    c.close()
    assert left == 0


def test_a_short_clock_pair_is_zero_hours_not_negative(jobs):
    """Found in the click-through: clocking in and out three minutes apart showed -0.44 h (the 30-minute lunch was taken off)."""
    from datetime import datetime
    from Timesheet import timesheets
    t0 = datetime(2026, 10, 21, 7, 0, 0)
    timesheets.punch("Wendy Worker", "in", when=t0)
    out = timesheets.punch("Wendy Worker", "out", when=datetime(2026, 10, 21, 7, 3, 0))
    assert out["duration"] == 0.0
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events WHERE employee = 'Wendy Worker'")
    c.close()


# ── Employee Handbook in the account menu ───────────────────────────────────

def test_the_account_menu_has_an_employee_handbook_item_right_below_tutorial():
    tour, book, theme = TS.index('id="btnTour"'), TS.index('id="btnHandbook"'), TS.index('id="btnTheme"')
    assert tour < book < theme                                                    # directly under Tutorial, above the theme switch
    for needle in ("Employee Handbook", 'id="handbookModal"', 'id="hbFrame"', "async function openHandbook", "/api/timesheet/handbook"):
        assert needle in TS, needle
    assert '$("#btnHandbook").hidden = false' in TS


def test_the_handbook_is_served_to_signed_in_workers_only_and_is_a_pdf():
    kit.use_tracker_backend()
    kit.add_login("Frank Trevino", contact_id=kit.FRANK, emp_id="HB1")
    try:
        assert client.get("/api/timesheet/handbook").status_code == 401
        r = client.get("/api/timesheet/handbook", headers={"Authorization": "Bearer " + auth.make_token("Frank Trevino", "employee")})
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
        assert "inline" in r.headers["content-disposition"] and len(r.content) > 50_000
    finally:
        kit.release()
        c = tdb.get_connection()
        with c:
            c.execute("DELETE FROM employees WHERE emp_id = 'HB1'")
        c.close()


def test_the_handbook_ships_in_the_update_resources():
    src = ROOT / "deploy" / "installer" / "module-src" / "resources" / "static" / "employee-handbook.pdf"
    assert src.is_file() and src.read_bytes() == (ROOT / "access-hub" / "static" / "employee-handbook.pdf").read_bytes()


def test_the_pto_page_is_a_three_column_matrix_pto_holiday_then_sick_unpaid_authorized():
    assert "grid-template-columns:repeat(3, minmax(0, 1fr))" in TS
    i, j, k = TS.index('section("PTO " + data.year'), TS.index('"Paid holiday hours " + hol.year'), TS.index('section("Sick leave and other time off"')
    assert i < j < k and 'section("Year end"' not in TS                           # the four rows, and no Year end block
    pto_rows = TS[i:j]
    assert pto_rows.count("tile(") == 6                                          # two rows of three
    holiday = TS[j:k]
    assert 'tile("Earned"' not in holiday and '"Earned", ' not in holiday.split("tbody")[0]       # no Earned tile or column for paid holiday
    assert holiday.count("tile(") == 3 and "Carried Forward + Earned" in holiday               # carried, used, available - same wording
    sick = TS[k:TS.index("const elig = data.eligibility;")]
    assert sick.index("Sick leave left") < sick.index("Unpaid time off used") < sick.index("Authorized absence used")


def test_nothing_behind_the_tour_can_be_clicked_and_the_holiday_months_table_is_gone():
    for needle in (".tour-block {", 'class: "tour-block"', "document.body.append(tour.block, tour.spot, tour.card)", "if (tour.block) tour.block.remove()",
                   "if (tour.card) return; toggleUserMenu();"):
        assert needle in TS, needle
    assert "hol.periods" not in TS                                               # no months table under paid holiday


def test_the_worker_can_revoke_approved_time_off_and_the_holiday_card_shows_the_earned_hours():
    for needle in ('id="toRevokeModal"', "function openRevoke", "/revoke", 'text: "Revoke"', "r.revocable", "Keep my time off"):
        assert needle in TS, needle
    # the first card carries the total (carried + earned) with the carried-forward hours in small text; Available keeps its own caption
    assert 'tile("Carried Forward + Earned", h(hol.carry + hol.earned)' in TS and '"Carried forward: " + h(hol.carry)' in TS and "s small" in TS
    assert 'tile("Available", h(hol.available), "Carried Forward + Earned' in TS and "Earned (" not in TS


def test_past_weeks_are_read_only_for_workers_there_is_no_type_a_correction_mode():
    i = TS.index("function isRequestMode() {")
    assert TS[i:i + 80].split("\n")[1].strip() == "return false;"            # the old "send it for review" mode is switched off
    assert "locked and cannot be edited" in (ROOT / "Timesheet" / "weekstatus.py").read_text(encoding="utf-8")
    assert "send a change request" not in (ROOT / "Timesheet" / "weekstatus.py").read_text(encoding="utf-8")
