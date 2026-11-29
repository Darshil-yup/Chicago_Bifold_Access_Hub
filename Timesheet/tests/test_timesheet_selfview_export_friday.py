"""
Three owner-reported fixes on the Timesheet page.

1. Self view: an elevated person who flips to "Self view" must see only their own
   rows on My weekly hours (and the other personal pages), not the shop's.
2. Export menu: "This week - All workers" appeared twice when "All Workers
   (Combined)" was selected; each entry must be distinct and build the right URL.
3. Friday reminder: on Fridays the Submit week button pulses (a static ring under
   reduced motion) until the week is submitted, with a one-line hint beside it.

The pure helpers sit between `// <pure-helpers>` markers in the page so they can
be run under node; the wiring is pinned with page guards.
"""
import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "Timesheet" / "templates" / "timesheet.html"
PACKED = REPO_ROOT / "deploy" / "installer" / "module-src" / "resources" / "templates" / "timesheet.html"
NODE = shutil.which("node")

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture(scope="module")
def page() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def _helpers(page: str) -> str:
    return page.split("// <pure-helpers>")[1].split("// </pure-helpers>")[0]


def _run(page: str, expr: str):
    script = _helpers(page) + f"\nconsole.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def test_the_packaged_page_is_the_same_file():
    assert PACKED.read_bytes() == TEMPLATE.read_bytes()


# ── 3. Friday reminder ─────────────────────────────────────────────────────

@node
@pytest.mark.parametrize("y, m, d, expected", [
    (2026, 11, 5, True),      # Thursday
    (2026, 11, 6, True),      # Friday
    (2026, 11, 7, False), (2026, 11, 8, False), (2026, 11, 9, False), (2026, 11, 10, False), (2026, 11, 11, False),
])
def test_is_submit_reminder_day(page, y, m, d, expected):
    assert (date(y, m, d).weekday() in (3, 4)) is expected
    assert _run(page, f"isSubmitReminderDay(new Date({y}, {m - 1}, {d}, 9, 30))") is expected


@node
def test_reminder_needs_a_friday_an_open_own_current_week_that_can_be_submitted(page):
    base = {"friday": True, "own": True, "status": "open", "weekStart": "2026-11-01", "currentWeek": "2026-11-01", "canSubmit": True}

    def remind(**over):
        return _run(page, "shouldRemindSubmit(" + json.dumps({**base, **over}) + ")")

    assert remind() is True
    assert remind(status="returned") is True               # reopened for corrections: still not submitted
    assert remind(status="submitted") is False             # stops as soon as the week is submitted
    assert remind(status="approved") is False
    assert remind(status="submitted", friday=True, canSubmit=True) is False
    assert remind(friday=False) is False
    assert remind(own=False) is False                      # an admin looking at someone else's sheet
    assert remind(weekStart="2026-10-25") is False         # a past week
    assert remind(canSubmit=False) is False                # the button is disabled: nothing to nudge


@node
def test_reminder_day_name_in_the_hint(page):
    assert _run(page, "reminderDayName(new Date(2026, 10, 5, 9))") == "Thursday"
    assert _run(page, "reminderDayName(new Date(2026, 10, 6, 9))") == "Friday"


def test_signoff_uses_the_helpers_and_adds_the_hint(page):
    body = page.split("function renderSignoff()")[1].split("async function soAct")[0]
    assert "shouldRemindSubmit({" in body and "isSubmitReminderDay(new Date())" in body
    assert 'classList.add("remind")' in body
    assert "reminderDayName(new Date())" in body and ": remember to submit your week." in body


def test_reminder_css_pulses_and_respects_reduced_motion(page):
    assert re.search(r"\.btn\.remind\s*\{[^}]*animation:\s*remindPulse\s+1\.5s", page)
    assert "@keyframes remindPulse" in page
    reduced = page.split("@media (prefers-reduced-motion: reduce)")[1]
    block = reduced.split("}")[0] + "}" + reduced.split("}")[1]
    assert ".btn.remind" in block and "animation:none" in block.replace(" ", "")
    assert "box-shadow" in block                            # a static ring instead


# ── 2. Export menu ─────────────────────────────────────────────────────────

@node
def test_export_menu_all_workers_hides_the_selected_worker_entry(page):
    assert _run(page, 'exportMenuModel("__all__", "Chris")') == {"one": None}
    assert _run(page, 'exportMenuModel("all", "Chris")') == {"one": None}


@node
def test_export_menu_names_the_selected_worker(page):
    assert _run(page, 'exportMenuModel("James Doyle", "Chris")') == {"one": {"label": "James Doyle", "employee": "James Doyle"}}
    assert _run(page, 'exportMenuModel("", "Chris")') == {"one": {"label": "Chris", "employee": "Chris"}}
    assert _run(page, 'exportMenuModel("A One, B Two ,C", "Chris")') == \
        {"one": {"label": "3 selected workers", "employee": "A One,B Two,C"}}


def test_export_entries_are_wired_to_the_model(page):
    sync = page.split("function syncExportNames()")[1].split("function selectWorker")[0]
    # Deliberately changed: one set of entries (class export-opt-one) shared by every format, chosen in the menu's format row.
    assert "exportMenuModel(" in sync and "export-opt-one" in sync and ".hidden = " in sync
    click = page.split('for (const opt of expDrop.querySelectorAll(".export-opt")) {')[1].split("setExportFormat(fmt);")[0]
    assert 'employee: "__all__"' in click and "week: state.weekStart" in click
    assert "exportMenuModel(" in click and "employee: m.one.employee" in click
    assert "This week — All workers" not in page.split("function syncExportNames()")[1].split("function selectWorker")[0]


# ── 1. Self view ───────────────────────────────────────────────────────────

@node
def test_rows_of_employee_keeps_only_that_person(page):
    rows = [{"employee": "Chris", "n": 1}, {"employee": "James Doyle", "n": 2}, {"employee": " chris ", "n": 3}]
    got = _run(page, "rowsOfEmployee(" + json.dumps(rows) + ', "Chris")')
    assert [r["n"] for r in got] == [1, 3]
    assert _run(page, 'rowsOfEmployee([{"employee":"A"}], "")') == []


def test_my_weekly_hours_asks_for_and_shows_only_the_own_rows_in_self_view(page):
    body = page.split("async function loadPeople()")[1].split("async function loadStatus()")[0]
    assert "onlySelf()" in body
    assert 'qs.set("employee", state.user.name)' in body
    assert "rowsOfEmployee(data.rows, state.user.name)" in body
    # the all-employees behaviour of the Admin view is untouched
    assert 'if ($("#ehEmp").value) qs.set("employee", $("#ehEmp").value);' in body


def test_other_personal_pages_are_pinned_to_the_signed_in_user_in_self_view(page):
    for fn, end in (("async function loadWeek()", "state.weekStart = state.week.week_start"),
                    ("async function loadMyClock()", "const qs = new URLSearchParams()"),
                    ("async function loadMyJobs()", "const data = await call")):
        body = page.split(fn)[1].split(end)[0]
        assert "if (onlySelf()) state.viewing = state.user.name;" in body, fn


def test_only_self_is_false_in_the_admin_view_and_the_embedded_editor(page):
    body = page.split("function onlySelf()")[1].split("\n  }\n")[0]
    assert "embedded" in body and "adminMode" in body


# ── the server keeps honouring the employee filter (nothing weakened) ───────

def test_server_narrows_employee_hours_for_an_elevated_user_who_asks_for_one_person(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from Timesheet import auth, db as tdb, weeks

    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)
    wk = weeks.week_start(date.today()).isoformat()
    conn = tdb.get_connection(path)
    with conn:
        for emp_id, name in (("CL", "Chris"), ("JD", "James Doyle")):
            conn.execute("INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES (?,?,?,?,1)",
                         (emp_id, name, auth.hash_secret("1234"), "employee"))
            conn.execute(
                "INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, "
                "week_start, week_no, year, status, created_at, updated_at) VALUES (?,?,?,?,?,0,5,0,0,0,0,0,5,?,?,?,?,?,?)",
                (emp_id + "1", name, "Overhead", "Shop Work", "", wk, weeks.week_number(date.fromisoformat(wk)),
                 date.fromisoformat(wk).year, "", "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
    conn.close()

    from Timesheet.routes import router
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    hdr = {"Authorization": "Bearer " + auth.make_token("Chris", "admin")}
    everyone = c.get("/api/timesheet/reports/employee-hours", headers=hdr).json()["rows"]
    assert {r["employee"] for r in everyone} == {"Chris", "James Doyle"}
    mine = c.get("/api/timesheet/reports/employee-hours?employee=Chris", headers=hdr).json()["rows"]
    assert {r["employee"] for r in mine} == {"Chris"}
    # a plain employee never gets anyone else, whatever they ask for
    emp = {"Authorization": "Bearer " + auth.make_token("James Doyle", "employee")}
    got = c.get("/api/timesheet/reports/employee-hours?employee=Chris", headers=emp).json()["rows"]
    assert {r["employee"] for r in got} == {"James Doyle"}
