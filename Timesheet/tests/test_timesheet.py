"""
Tests for the timesheet module.

Every test runs against a fresh temporary SQLite file, so nothing here touches
the real timesheet.db and the suite needs neither Access nor the workbook.

    pytest Timesheet/tests -q          # from the repo root
"""
from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from Timesheet import auth, db as tdb, reports, timesheets, weeks  # noqa: E402


# ── fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A seeded, empty-of-entries database, wired in as the module default."""
    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)

    conn = tdb.get_connection(path)
    with conn:
        conn.execute(
            "INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES (?,?,?,?,1)",
            ("CL", "Chris", auth.hash_secret("8026"), "employee"),
        )
        conn.execute(
            "INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES (?,?,?,?,1)",
            ("EI", "Emanuel", auth.hash_secret("8018"), "employee"),
        )
        conn.executemany(
            "INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) "
            "VALUES (?,?,?,?,?,1)",
            [
                (1, "Alamo Glass", "Men Of Nehemiah", "Alamo Glass: Men Of Nehemiah", "FAB"),
                (14, "D&M Fabrications, Inc.", "Overhead", "D&M: Overhead", "OVHD"),
                (16, "D&M Fabrications, Inc.", "Time Off", "D&M: Time Off", "PTO"),
            ],
        )
        conn.executemany(
            "INSERT INTO service_items (type, item, position) VALUES (?,?,?)",
            [("FAB", "Cutting", 0), ("FAB", "Assembly", 1),
             ("OVHD", "Shop Work", 0), ("OVHD", "Training", 1),
             ("PTO", "P.T.O.", 0)],
        )
        conn.execute(
            "INSERT INTO projects (sq, priority, customer, job_name, status, panel_count) "
            "VALUES (1, 7, 'Alamo Glass', 'Men Of Nehemiah', 'Relased for Fabrication', 12)"
        )
        conn.execute(
            "INSERT INTO projects (sq, priority, customer, job_name, status, panel_count) "
            "VALUES (2, 3, 'Advance Glass Inc IL', 'AUto Showrom', 'Relased for Fabrication', NULL)"
        )
    conn.close()
    tdb.set_setting("admin_password_hash", auth.hash_secret("CBF@2021"))
    return path


@pytest.fixture()
def client(db):
    from Timesheet.routes import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _login(client, name="Chris", pin="8026") -> str:
    r = client.post("/api/timesheet/auth/login", json={"name": name, "pin": pin})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _admin_login(client, name="Chris", pin="8026") -> str:
    """An employee token upgraded through the admin padlock."""
    token = _login(client, name, pin)
    r = client.post("/api/timesheet/auth/admin", json={"password": "CBF@2021"},
                    headers=_hdr(token))
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _hdr(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _row(**kw) -> dict:
    base = {"id": "", "job": "", "service_item": "", "notes": "", "status": "",
            "sun": 0, "mon": 0, "tue": 0, "wed": 0, "thu": 0, "fri": 0, "sat": 0}
    base.update(kw)
    return base


# ── week arithmetic ─────────────────────────────────────────────────────────

class TestWeeks:
    def test_week_start_is_always_sunday(self):
        for d in (date(2026, 7, 5), date(2026, 7, 8), date(2026, 7, 11)):
            assert weeks.week_start(d) == date(2026, 7, 5)

    def test_matches_excel_weeknum(self):
        # The workbook's own numbers: 2026-07-05 opened week 28, and the
        # first 2025 data week (45) started 2025-11-02.
        assert weeks.week_number(date(2026, 7, 5)) == 28
        assert weeks.start_of_week(2025, 45) == date(2025, 11, 2)
        assert weeks.week_number(date(2025, 11, 3)) == 45

    def test_january_first_is_week_one(self):
        # Excel's convention, not ISO — ISO would call 2026-01-01 week 1 of
        # 2026 but 2021-01-01 week 53 of 2020.
        for year in range(2020, 2031):
            assert weeks.week_number(date(year, 1, 1)) == 1

    def test_round_trips_through_start_of_week(self):
        for d in (date(2025, 12, 28), date(2026, 1, 3), date(2026, 6, 30)):
            start = weeks.week_start(d)
            assert weeks.start_of_week(weeks.week_year(d), weeks.week_number(d)) == start

    def test_label_matches_workbook_header(self):
        assert weeks.label(date(2026, 7, 5)) == "07/05/2026 - 07/11/2026"


# ── validation ──────────────────────────────────────────────────────────────

class TestValidation:
    def clean(self, rows):
        return [timesheets._clean(r) for r in rows]

    def test_clean_week_has_no_problems(self):
        rows = self.clean([_row(job="Men Of Nehemiah", service_item="Cutting", mon=8)])
        assert timesheets.validate_rows(rows) == {}

    def test_hours_without_a_job(self):
        rows = self.clean([_row(mon=4)])
        assert timesheets.validate_rows(rows) == {0: "Missing job selection"}

    def test_job_without_a_service_item(self):
        rows = self.clean([_row(job="Men Of Nehemiah", mon=4)])
        assert timesheets.validate_rows(rows) == {0: "Select a service item"}

    def test_job_without_time(self):
        rows = self.clean([_row(job="Men Of Nehemiah", service_item="Cutting")])
        assert timesheets.validate_rows(rows) == {0: "Enter time"}

    def test_duplicate_job_and_item(self):
        rows = self.clean([
            _row(job="Men Of Nehemiah", service_item="Cutting", mon=4),
            _row(job="Men Of Nehemiah", service_item="Cutting", tue=4),
        ])
        assert timesheets.validate_rows(rows) == {1: "Duplicate entry"}

    def test_notes_distinguish_otherwise_identical_rows(self):
        rows = self.clean([
            _row(job="Men Of Nehemiah", service_item="Cutting", notes="frame", mon=4),
            _row(job="Men Of Nehemiah", service_item="Cutting", notes="sill", tue=4),
        ])
        assert timesheets.validate_rows(rows) == {}

    def test_a_bank_row_and_its_pay_row_are_not_duplicates(self):
        # A recall creates the Pay row from the Bank row, identical but for
        # status. Treating that as a duplicate left the week unsaveable.
        rows = self.clean([
            _row(job="Overhead", service_item="Shop Work", status="Bank", mon=4),
            _row(job="Overhead", service_item="Shop Work", status="Pay", mon=2),
        ])
        assert timesheets.validate_rows(rows) == {}

    def test_two_rows_of_the_same_status_are_still_duplicates(self):
        rows = self.clean([
            _row(job="Overhead", service_item="Shop Work", status="Bank", mon=4),
            _row(job="Overhead", service_item="Shop Work", status="Bank", mon=2),
        ])
        assert timesheets.validate_rows(rows) == {1: "Duplicate entry"}

    def test_blank_row_between_entries(self):
        rows = self.clean([
            _row(job="Men Of Nehemiah", service_item="Cutting", mon=4),
            _row(),
            _row(job="Overhead", service_item="Shop Work", tue=4),
        ])
        assert timesheets.validate_rows(rows) == {1: "Intermediate empty row"}

    def test_trailing_blank_row_is_fine(self):
        rows = self.clean([_row(job="Overhead", service_item="Shop Work", mon=4), _row()])
        assert timesheets.validate_rows(rows) == {}

    def test_negative_hours_are_floored_not_stored(self):
        assert timesheets._clean(_row(mon=-5))["mon"] == 0

    def test_more_than_a_day_in_one_cell_is_rejected(self):
        # "99" typed where "9" was meant. The workbook checked only that the
        # cell was numeric, and an HTML max attribute does not stop a typed
        # value — so 99 hours in one day used to save silently.
        rows = self.clean([_row(job="Men Of Nehemiah", service_item="Cutting", mon=99)])
        assert timesheets.validate_rows(rows) == {0: "No more than 24 hours in a day"}

    def test_exactly_24_hours_is_allowed(self):
        rows = self.clean([_row(job="Men Of Nehemiah", service_item="Cutting", mon=24)])
        assert timesheets.validate_rows(rows) == {}

    def test_a_day_over_24_across_several_rows_is_rejected(self):
        rows = self.clean([
            _row(job="Men Of Nehemiah", service_item="Cutting", mon=10),
            _row(job="Men Of Nehemiah", service_item="Assembly", mon=10),
            _row(job="Overhead", service_item="Shop Work", mon=10),
        ])
        problems = timesheets.validate_rows(rows)
        # Every contributing row is flagged, so it is clear which to correct.
        assert set(problems) == {0, 1, 2}
        assert all("Monday totals 30 hours" == m for m in problems.values())

    def test_a_day_at_24_across_rows_is_allowed(self):
        rows = self.clean([
            _row(job="Men Of Nehemiah", service_item="Cutting", mon=12),
            _row(job="Overhead", service_item="Shop Work", mon=12),
        ])
        assert timesheets.validate_rows(rows) == {}

    def test_a_real_problem_is_not_masked_by_the_day_total(self):
        rows = self.clean([
            _row(job="Men Of Nehemiah", mon=20),                       # no service item
            _row(job="Overhead", service_item="Shop Work", mon=20),
        ])
        problems = timesheets.validate_rows(rows)
        assert problems[0] == "Select a service item"
        assert "Monday totals" in problems[1]

    def test_non_numeric_hours_become_zero(self):
        # The workbook popped "Only numeric value allowed!" from a Change event;
        # a JSON client can simply post a string.
        assert timesheets._clean(_row(mon="lots"))["mon"] == 0


# ── saving and loading ──────────────────────────────────────────────────────

class TestSaveWeek:
    def test_round_trip(self, db):
        wk = weeks.week_start(date.today())
        saved = timesheets.save_week("Chris", wk, [
            _row(job="Men Of Nehemiah", service_item="Cutting", mon=8, tue=4),
            _row(job="Overhead", service_item="Shop Work", wed=2),
        ])
        assert len(saved["rows"]) == 2
        assert saved["logged_total"] == 14
        assert saved["logged_daily"]["mon"] == 8
        assert saved["week_no"] == weeks.week_number(wk)

    def test_ids_are_assigned_and_stable(self, db):
        wk = weeks.week_start(date.today())
        first = timesheets.save_week("Chris", wk, [
            _row(job="Men Of Nehemiah", service_item="Cutting", mon=8)])
        entry_id = first["rows"][0]["id"]
        assert entry_id.startswith("CL")

        again = timesheets.save_week("Chris", wk, [
            _row(id=entry_id, job="Men Of Nehemiah", service_item="Cutting", mon=6)])
        assert again["rows"][0]["id"] == entry_id
        assert again["rows"][0]["mon"] == 6

    def test_omitted_rows_are_deleted(self, db):
        wk = weeks.week_start(date.today())
        timesheets.save_week("Chris", wk, [
            _row(job="Men Of Nehemiah", service_item="Cutting", mon=8),
            _row(job="Overhead", service_item="Shop Work", tue=8),
        ])
        after = timesheets.save_week("Chris", wk, [
            _row(job="Overhead", service_item="Shop Work", tue=8)])
        assert [r["job"] for r in after["rows"]] == ["Overhead"]

    def test_refuses_an_invalid_week(self, db):
        wk = weeks.week_start(date.today())
        with pytest.raises(timesheets.ValidationError) as e:
            timesheets.save_week("Chris", wk, [_row(job="Men Of Nehemiah", mon=8)])
        assert e.value.rows == {0: "Select a service item"}

    def test_nothing_is_written_when_validation_fails(self, db):
        wk = weeks.week_start(date.today())
        timesheets.save_week("Chris", wk, [
            _row(job="Overhead", service_item="Shop Work", mon=8)])
        with pytest.raises(timesheets.ValidationError):
            timesheets.save_week("Chris", wk, [
                _row(job="Overhead", service_item="Shop Work", mon=8),
                _row(job="Men Of Nehemiah", tue=4),
            ])
        assert len(timesheets.load_week("Chris", wk)["rows"]) == 1

    def test_an_impossible_day_is_refused_by_the_api(self, db):
        wk = weeks.week_start(date.today())
        with pytest.raises(timesheets.ValidationError):
            timesheets.save_week("Chris", wk, [
                _row(job="Men Of Nehemiah", service_item="Cutting", mon=99)])
        assert timesheets.load_week("Chris", wk)["rows"] == []

    def test_row_cap(self, db):
        wk = weeks.week_start(date.today())
        rows = [_row(job="Overhead", service_item="Shop Work", notes=str(i), mon=1)
                for i in range(tdb.MAX_ROWS_PER_WEEK + 1)]
        with pytest.raises(timesheets.ValidationError):
            timesheets.save_week("Chris", wk, rows)

    def test_weeks_do_not_bleed_into_each_other(self, db):
        wk = weeks.week_start(date.today())
        prev = date.fromordinal(wk.toordinal() - 7)
        timesheets.save_week("Chris", wk, [
            _row(job="Overhead", service_item="Shop Work", mon=8)])
        timesheets.save_week("Chris", prev, [
            _row(job="Overhead", service_item="Training", tue=4)])
        assert timesheets.load_week("Chris", wk)["logged_total"] == 8
        assert timesheets.load_week("Chris", prev)["logged_total"] == 4

    def test_employees_do_not_bleed_into_each_other(self, db):
        wk = weeks.week_start(date.today())
        timesheets.save_week("Chris", wk, [_row(job="Overhead", service_item="Shop Work", mon=8)])
        assert timesheets.load_week("Emanuel", wk)["rows"] == []

    def test_unknown_employee_is_rejected(self, db):
        with pytest.raises(timesheets.ValidationError):
            timesheets.save_week("Nobody", weeks.week_start(date.today()),
                                 [_row(job="Overhead", service_item="Shop Work", mon=8)])


# ── clock ───────────────────────────────────────────────────────────────────

class TestClock:
    def test_in_then_out_deducts_lunch(self, db):
        day = datetime(2026, 7, 6, 8, 0)
        timesheets.punch("Chris", "in", when=day)
        out = timesheets.punch("Chris", "out", when=day.replace(hour=16, minute=30))
        assert out["duration"] == 8.0        # 8.5 elapsed, less the half-hour lunch

    def test_no_lunch_keeps_the_full_span(self, db):
        day = datetime(2026, 7, 6, 8, 0)
        timesheets.punch("Chris", "in", when=day)
        out = timesheets.punch("Chris", "out", when=day.replace(hour=16), no_lunch=True)
        assert out["duration"] == 8.0

    def test_second_punch_overwrites_the_same_day(self, db):
        day = datetime(2026, 7, 6, 8, 0)
        timesheets.punch("Chris", "in", when=day)
        again = timesheets.punch("Chris", "in", when=day.replace(hour=9))
        assert again["clock_in"].endswith("09:00:00")
        assert timesheets.today_punch("Chris", on=date(2026, 7, 6))["clock_in"].endswith("09:00:00")

    def test_out_before_in_does_not_go_negative_beyond_the_lunch(self, db):
        # The workbook's own formula floors the span at zero and then still
        # subtracts lunch, giving -0.5. Reproduced rather than "fixed", so a
        # migrated row and a new one agree.
        day = datetime(2026, 7, 6, 16, 0)
        timesheets.punch("Chris", "in", when=day)
        out = timesheets.punch("Chris", "out", when=day.replace(hour=8))
        assert out["duration"] == -0.5

    def test_clock_shows_up_on_the_week(self, db):
        timesheets.punch("Chris", "in", when=datetime(2026, 7, 6, 8, 0))
        timesheets.punch("Chris", "out", when=datetime(2026, 7, 6, 16, 30))
        week = timesheets.load_week("Chris", date(2026, 7, 5))
        assert week["clocked_daily"]["mon"] == 8.0
        assert week["punches"]["mon"]["clock_in"].endswith("08:00:00")

    # ── the client's clock-out grace rule (2026-09-17) ──────────────────────
    # 7:53 is the expected clocked day. Up to 7 minutes short of it (7:46 to
    # 7:52) rounds up to a flat 7:45; further short than that, or at/over the
    # target, the real number stands.
    # Clock-in fixed at 8:00; out-time is chosen so the RAW duration (elapsed
    # less the 30-minute lunch) lands exactly on the worked time being tested.
    @pytest.mark.parametrize("out_hour,out_minute,expected", [
        (16, 23, 7 + 53 / 60),   # exactly the target - shown as-is, not rounded
        (16, 21, 7.75),          # 2 min short - within grace, rounds to 7:45
        (16, 18, 7.75),          # 5 min short - within grace, rounds to 7:45
        (16, 16, 7.75),          # 7 min short - the edge of the grace window
        (16, 15, 7 + 45 / 60),   # 8 min short - past grace, real number (== 7:45 anyway)
        (15, 53, 7 + 23 / 60),   # well short - real number, unrounded
        (15, 30, 7.0),           # well short - real number, unrounded
        (17, 0, 8.5),            # overtime - real number, never capped
    ])
    def test_shift_grace_rounding(self, db, out_hour, out_minute, expected):
        day = datetime(2026, 7, 6, 8, 0)
        timesheets.punch("Chris", "in", when=day)
        out = timesheets.punch("Chris", "out",
                               when=day.replace(hour=out_hour, minute=out_minute))
        assert out["duration"] == round(expected, 2)


# ── bank hours ──────────────────────────────────────────────────────────────

class TestBank:
    def test_balance_is_bank_minus_pay(self, db):
        wk = weeks.week_start(date.today())
        timesheets.save_week("Chris", wk, [
            _row(job="Overhead", service_item="Shop Work", status="Bank", mon=6)])
        assert timesheets.bank_hours("Chris") == 6

    def test_recall_moves_hours_into_a_payable_row(self, db):
        wk = weeks.week_start(date.today())
        saved = timesheets.save_week("Chris", wk, [
            _row(job="Overhead", service_item="Shop Work", status="Bank", mon=6)])
        entry_id = saved["rows"][0]["id"]

        timesheets.recall_bank_hours("Chris", entry_id, 2, "mon")
        week = timesheets.load_week("Chris", wk)
        by_status = {r["status"]: r for r in week["rows"]}
        assert by_status["Bank"]["mon"] == 4
        assert by_status["Pay"]["mon"] == 2
        assert timesheets.bank_hours("Chris") == 2   # 4 banked less 2 paid

    def test_the_week_is_still_saveable_after_a_recall(self, db):
        # Regression: the Pay row the recall creates matched its Bank row on
        # job/item/notes, so the very next save failed on "Duplicate entry".
        wk = weeks.week_start(date.today())
        saved = timesheets.save_week("Chris", wk, [
            _row(job="Overhead", service_item="Shop Work", status="Bank", mon=6)])
        timesheets.recall_bank_hours("Chris", saved["rows"][0]["id"], 2, "mon")

        week = timesheets.load_week("Chris", wk)
        again = timesheets.save_week("Chris", wk, week["rows"])
        assert {r["status"] for r in again["rows"]} == {"Bank", "Pay"}
        assert timesheets.bank_hours("Chris") == 2

    def test_cannot_recall_more_than_is_banked(self, db):
        wk = weeks.week_start(date.today())
        saved = timesheets.save_week("Chris", wk, [
            _row(job="Overhead", service_item="Shop Work", status="Bank", mon=6)])
        with pytest.raises(timesheets.ValidationError):
            timesheets.recall_bank_hours("Chris", saved["rows"][0]["id"], 9, "mon")

    def test_cannot_recall_from_a_normal_row(self, db):
        wk = weeks.week_start(date.today())
        saved = timesheets.save_week("Chris", wk, [
            _row(job="Overhead", service_item="Shop Work", mon=6)])
        with pytest.raises(timesheets.ValidationError):
            timesheets.recall_bank_hours("Chris", saved["rows"][0]["id"], 2, "mon")

    def test_day_name_is_validated(self, db):
        wk = weeks.week_start(date.today())
        saved = timesheets.save_week("Chris", wk, [
            _row(job="Overhead", service_item="Shop Work", status="Bank", mon=6)])
        with pytest.raises(timesheets.ValidationError):
            timesheets.recall_bank_hours("Chris", saved["rows"][0]["id"], 2, "funday")


# ── reports ─────────────────────────────────────────────────────────────────

class TestReports:
    @pytest.fixture(autouse=True)
    def seeded(self, db):
        wk = weeks.week_start(date.today())
        timesheets.save_week("Chris", wk, [
            _row(job="Men Of Nehemiah", service_item="Cutting", mon=8, tue=8),
            _row(job="Men Of Nehemiah", service_item="Assembly", wed=4),
            _row(job="Overhead", service_item="Shop Work", thu=3),
            _row(job="Overhead", service_item="Training", fri=5),
            _row(job="Time Off", service_item="P.T.O.", sat=2),
        ])
        timesheets.save_week("Emanuel", wk, [
            _row(job="Men Of Nehemiah", service_item="Cutting", mon=6)])

    def test_job_hours_target_and_ratio(self):
        row = next(r for r in reports.job_hours() if r["job_name"] == "Men Of Nehemiah")
        assert row["panel_count"] == 12
        assert row["target_hours"] == 84            # 12 panels x 7 hours
        assert row["used_hours"] == 26              # 20 from Chris + 6 from Emanuel
        assert row["ratio"] == pytest.approx(26 / 84, abs=1e-4)
        assert row["hours_per_panel"] == pytest.approx(2.2, abs=0.05)
        assert row["tasks"] == {"Cutting": 22, "Assembly": 4}

    def test_zero_panel_job_has_no_ratio_instead_of_dividing_by_zero(self):
        row = next(r for r in reports.job_hours() if r["job_name"] == "AUto Showrom")
        assert row["target_hours"] is None
        assert row["ratio"] is None
        assert row["used_hours"] == 0

    def test_job_hours_lists_projects_with_no_time(self):
        assert "AUto Showrom" in {r["job_name"] for r in reports.job_hours()}

    def test_job_employee_split(self):
        data = reports.job_employee_hours("Men Of Nehemiah")
        assert data["total_hours"] == 26
        assert data["task_totals"] == {"Cutting": 22, "Assembly": 4}
        by_name = {e["employee"]: e for e in data["employees"]}
        assert by_name["Chris"]["total_hours"] == 20
        assert by_name["Emanuel"]["tasks"] == {"Cutting": 6}

    def test_employee_hours_buckets(self):
        row = next(r for r in reports.employee_hours() if r["employee"] == "Chris")
        assert row["total"] == 30
        assert row["training"] == 5      # Overhead / Training, split out of overhead
        assert row["overhead"] == 3      # Overhead, less training
        assert row["pto"] == 2
        assert row["project"] == 20      # the residual
        assert row["project_pct"] == pytest.approx(20 / 30, abs=1e-4)

    def test_employee_hours_percentages_sum_to_one(self):
        for row in reports.employee_hours():
            total = sum(row[k] for k in ("project_pct", "overhead_pct", "training_pct", "pto_pct"))
            assert total == pytest.approx(1.0, abs=1e-4)

    def test_project_status_is_priority_ordered(self):
        rows = reports.project_status()
        assert [r["priority"] for r in rows] == sorted(r["priority"] for r in rows)


# ── HTTP ────────────────────────────────────────────────────────────────────

class TestAuthRoutes:
    def test_login_returns_a_token(self, client):
        r = client.post("/api/timesheet/auth/login", json={"name": "Chris", "pin": "8026"})
        assert r.status_code == 200
        assert r.json()["role"] == "employee"
        assert auth.read_token(r.json()["token"])["name"] == "Chris"

    def test_wrong_pin_is_rejected(self, client):
        r = client.post("/api/timesheet/auth/login", json={"name": "Chris", "pin": "0000"})
        assert r.status_code == 401

    def test_unknown_name_looks_exactly_like_a_wrong_pin(self, client):
        unknown = client.post("/api/timesheet/auth/login", json={"name": "Ghost", "pin": "0000"})
        wrong = client.post("/api/timesheet/auth/login", json={"name": "Chris", "pin": "0000"})
        assert unknown.status_code == wrong.status_code == 401
        assert unknown.json()["detail"] == wrong.json()["detail"]

    def test_lockout_after_repeated_failures(self, client):
        for _ in range(auth.MAX_FAILURES):
            client.post("/api/timesheet/auth/login", json={"name": "Chris", "pin": "0000"})
        r = client.post("/api/timesheet/auth/login", json={"name": "Chris", "pin": "8026"})
        assert r.status_code == 429
        assert "Retry-After" in r.headers

    def test_data_routes_need_a_token(self, client):
        assert client.get("/api/timesheet/week").status_code == 401

    def test_a_forged_token_is_rejected(self, client):
        token = _login(client)
        assert client.get("/api/timesheet/week",
                          headers=_hdr(token[:-4] + "0000")).status_code == 401

    def test_admin_unlock(self, client):
        token = _login(client)
        r = client.post("/api/timesheet/auth/admin", json={"password": "CBF@2021"},
                        headers=_hdr(token))
        assert r.status_code == 200
        assert auth.read_token(r.json()["token"])["role"] == "admin"

    def test_wrong_admin_password(self, client):
        token = _login(client)
        r = client.post("/api/timesheet/auth/admin", json={"password": "nope"},
                        headers=_hdr(token))
        assert r.status_code == 401

    def test_reference_needs_no_token(self, client):
        r = client.get("/api/timesheet/reference")
        assert r.status_code == 200
        assert "Chris" in r.json()["employees"]

    def test_reference_carries_no_credentials(self, client):
        assert "pin" not in client.get("/api/timesheet/reference").text.lower()


class TestChangePin:
    """
    There was no way for a worker to reset their own PIN at all before this -
    migration 009 had to edit Timesheet/timesheet.db directly to give 11
    workers their first one.
    """

    def test_worker_can_change_their_own_pin(self, client):
        token = _login(client)
        r = client.post("/api/timesheet/auth/change-pin", headers=_hdr(token),
                        json={"old_pin": "8026", "new_pin": "4321"})
        assert r.status_code == 200, r.text

        # The old PIN no longer works; the new one does.
        assert client.post("/api/timesheet/auth/login",
                           json={"name": "Chris", "pin": "8026"}).status_code == 401
        assert client.post("/api/timesheet/auth/login",
                           json={"name": "Chris", "pin": "4321"}).status_code == 200

    def test_wrong_current_pin_is_rejected_without_changing_anything(self, client):
        token = _login(client)
        r = client.post("/api/timesheet/auth/change-pin", headers=_hdr(token),
                        json={"old_pin": "0000", "new_pin": "4321"})
        assert r.status_code == 401
        # The original PIN must still work - a rejected attempt changes nothing.
        assert client.post("/api/timesheet/auth/login",
                           json={"name": "Chris", "pin": "8026"}).status_code == 200

    def test_new_pin_must_be_four_digits(self, client):
        token = _login(client)
        for bad in ("12", "12345", "abcd", ""):
            r = client.post("/api/timesheet/auth/change-pin", headers=_hdr(token),
                            json={"old_pin": "8026", "new_pin": bad})
            assert r.status_code in (401, 422), bad

    def test_cannot_change_to_a_pin_already_in_use(self, client):
        """Emanuel's real PIN (8018) must not become available to Chris."""
        token = _login(client)
        r = client.post("/api/timesheet/auth/change-pin", headers=_hdr(token),
                        json={"old_pin": "8026", "new_pin": "8018"})
        assert r.status_code == 409
        # Nothing changed - Chris's original PIN still works.
        assert client.post("/api/timesheet/auth/login",
                           json={"name": "Chris", "pin": "8026"}).status_code == 200

    def test_a_worker_cannot_change_someone_elses_pin(self, client):
        """
        The endpoint takes no employee name - the token alone decides whose
        PIN changes, so there is no field to point at a colleague.
        """
        token = _login(client, "Chris", "8026")
        client.post("/api/timesheet/auth/change-pin", headers=_hdr(token),
                    json={"old_pin": "8026", "new_pin": "9999"})
        # Emanuel's PIN must be untouched by Chris's request.
        assert client.post("/api/timesheet/auth/login",
                           json={"name": "Emanuel", "pin": "8018"}).status_code == 200

    def test_change_pin_needs_a_token(self, client):
        r = client.post("/api/timesheet/auth/change-pin",
                        json={"old_pin": "8026", "new_pin": "4321"})
        assert r.status_code == 401

    def test_lockout_after_repeated_wrong_current_pin(self, client):
        token = _login(client)
        for _ in range(auth.MAX_FAILURES):
            client.post("/api/timesheet/auth/change-pin", headers=_hdr(token),
                        json={"old_pin": "0000", "new_pin": "4321"})
        r = client.post("/api/timesheet/auth/change-pin", headers=_hdr(token),
                        json={"old_pin": "8026", "new_pin": "4321"})
        assert r.status_code == 429


class TestWeekRoutes:
    def test_employee_cannot_read_another_persons_week(self, client):
        token = _login(client)
        r = client.get("/api/timesheet/week?employee=Emanuel", headers=_hdr(token))
        assert r.status_code == 403

    def test_employee_cannot_write_another_persons_week(self, client):
        token = _login(client)
        r = client.put("/api/timesheet/week", headers=_hdr(token), json={
            "employee": "Emanuel",
            "week_start": weeks.week_start(date.today()).isoformat(),
            "rows": [_row(job="Overhead", service_item="Shop Work", mon=8)],
        })
        assert r.status_code == 403

    def test_admin_can_read_anyone(self, client):
        token = _login(client)
        admin = client.post("/api/timesheet/auth/admin", json={"password": "CBF@2021"},
                            headers=_hdr(token)).json()["token"]
        r = client.get("/api/timesheet/week?employee=Emanuel", headers=_hdr(admin))
        assert r.status_code == 200
        assert r.json()["employee"] == "Emanuel"

    def test_employee_cannot_edit_a_past_week(self, client):
        token = _login(client)
        last_week = date.fromordinal(weeks.week_start(date.today()).toordinal() - 7)
        r = client.put("/api/timesheet/week", headers=_hdr(token), json={
            "employee": "Chris", "week_start": last_week.isoformat(),
            "rows": [_row(job="Overhead", service_item="Shop Work", mon=8)],
        })
        assert r.status_code == 403

    def test_admin_can_edit_a_past_week(self, client):
        token = _login(client)
        admin = client.post("/api/timesheet/auth/admin", json={"password": "CBF@2021"},
                            headers=_hdr(token)).json()["token"]
        last_week = date.fromordinal(weeks.week_start(date.today()).toordinal() - 7)
        # Without direct=true, timesheet admin is blocked with change_request action
        r_blocked = client.put("/api/timesheet/week", headers=_hdr(admin), json={
            "employee": "Chris", "week_start": last_week.isoformat(),
            "rows": [_row(job="Overhead", service_item="Shop Work", mon=8)],
        })
        assert r_blocked.status_code == 403
        assert r_blocked.json()["detail"]["action"] == "change_request"

        # With direct=true (internal fixtures / migration), save succeeds directly
        r = client.put("/api/timesheet/week?direct=true", headers=_hdr(admin), json={
            "employee": "Chris", "week_start": last_week.isoformat(),
            "rows": [_row(job="Overhead", service_item="Shop Work", mon=8)],
        })
        assert r.status_code == 200

    def test_validation_errors_name_the_rows(self, client):
        token = _login(client)
        r = client.put("/api/timesheet/week", headers=_hdr(token), json={
            "employee": "Chris",
            "week_start": weeks.week_start(date.today()).isoformat(),
            "rows": [_row(job="Men Of Nehemiah", mon=8)],
        })
        assert r.status_code == 422
        assert r.json()["detail"]["rows"] == {"0": "Select a service item"}

    def test_a_bad_date_is_a_400_not_a_500(self, client):
        token = _login(client)
        assert client.get("/api/timesheet/week?week_start=last-tuesday",
                          headers=_hdr(token)).status_code == 400

    def test_any_day_of_a_week_loads_that_week(self, client):
        token = _login(client)
        wk = weeks.week_start(date.today())
        mid = date.fromordinal(wk.toordinal() + 3).isoformat()
        r = client.get(f"/api/timesheet/week?week_start={mid}", headers=_hdr(token))
        assert r.json()["week_start"] == wk.isoformat()

    def test_report_task_columns_are_an_ordered_list(self, client):
        # Regression: the route spread the report dict over {"tasks": [...]},
        # and the report also had a `tasks` key, so the column list arrived as
        # a mapping and the drill-down table rendered nothing.
        # Admin: job costing is shop-wide data and is admin-gated.
        token = _admin_login(client)
        for url in ("/api/timesheet/reports/job-hours",
                    "/api/timesheet/reports/job-employee-hours?job=Men%20Of%20Nehemiah"):
            body = client.get(url, headers=_hdr(token)).json()
            assert isinstance(body["tasks"], list), url
            assert body["tasks"][0] == "Drawing Review", url
            assert len(body["tasks"]) == len(reports.TASK_COLUMNS), url

    def test_recall_is_admin_only(self, client):
        token = _login(client)
        r = client.post("/api/timesheet/week/recall-bank", headers=_hdr(token), json={
            "employee": "Chris", "entry_id": "x", "hours": 1, "day": "mon"})
        assert r.status_code == 403


class TestChangeRequests:
    """Worker-side POST/GET for past-week change requests."""

    @staticmethod
    def _seed_past_entry(client, admin_token) -> tuple[str, str]:
        """Admin writes a past week for Chris so the worker has a line to reference."""
        last_week = date.fromordinal(weeks.week_start(date.today()).toordinal() - 7)
        r = client.put("/api/timesheet/week?direct=true", headers=_hdr(admin_token), json={
            "employee": "Chris",
            "week_start": last_week.isoformat(),
            "rows": [_row(job="Overhead", service_item="Shop Work", mon=4)],
        })
        assert r.status_code == 200, r.text
        entry_id = r.json()["rows"][0]["id"]
        return entry_id, last_week.isoformat()

    def test_past_week_save_error_hints_at_change_request(self, client):
        """The 403 the worker gets on a past-week save should carry action=change_request."""
        token = _login(client)
        last_week = date.fromordinal(weeks.week_start(date.today()).toordinal() - 7)
        r = client.put("/api/timesheet/week", headers=_hdr(token), json={
            "employee": "Chris", "week_start": last_week.isoformat(),
            "rows": [_row(job="Overhead", service_item="Shop Work", mon=8)],
        })
        assert r.status_code == 403
        assert r.json()["detail"]["action"] == "change_request"

    def test_worker_can_submit_change_request(self, client):
        admin = _admin_login(client)
        entry_id, week_start = self._seed_past_entry(client, admin)
        token = _login(client)  # Chris, employee role
        r = client.post("/api/timesheet/change-requests", headers=_hdr(token), json={
            "entry_id": entry_id,
            "reason": "I forgot to log Tuesday afternoon on this line.",
            "tue": 4,
        })
        assert r.status_code == 201
        body = r.json()
        assert body["status"] == "pending"
        assert body["changes"] == {"tue": 4.0}
        assert body["week_start"] == week_start

    def test_worker_cannot_submit_empty_changes(self, client):
        admin = _admin_login(client)
        entry_id, _ = self._seed_past_entry(client, admin)
        token = _login(client)
        r = client.post("/api/timesheet/change-requests", headers=_hdr(token),
                        json={"entry_id": entry_id, "reason": "trying nothing"})
        assert r.status_code == 400

    def test_worker_cannot_request_someone_elses_line(self, client):
        admin = _admin_login(client)
        entry_id, _ = self._seed_past_entry(client, admin)
        # Log in as Emanuel and try to file a request against Chris's line.
        emanuel = _login(client, name="Emanuel", pin="8018")
        r = client.post("/api/timesheet/change-requests", headers=_hdr(emanuel), json={
            "entry_id": entry_id, "reason": "not mine", "tue": 4,
        })
        assert r.status_code == 403

    def test_change_request_for_current_week_is_400(self, client):
        """Current week is directly editable; a request for it is a UI bug."""
        token = _login(client)
        # Worker writes their current week themselves.
        this_week = weeks.week_start(date.today()).isoformat()
        r = client.put("/api/timesheet/week", headers=_hdr(token), json={
            "employee": "Chris", "week_start": this_week,
            "rows": [_row(job="Overhead", service_item="Shop Work", mon=4)],
        })
        assert r.status_code == 200, r.text
        entry_id = r.json()["rows"][0]["id"]
        r2 = client.post("/api/timesheet/change-requests", headers=_hdr(token), json={
            "entry_id": entry_id, "reason": "should not need this", "tue": 3,
        })
        assert r2.status_code == 400

    def test_unknown_entry_id_is_404(self, client):
        token = _login(client)
        r = client.post("/api/timesheet/change-requests", headers=_hdr(token), json={
            "entry_id": "NOPE", "reason": "typo", "mon": 3,
        })
        assert r.status_code == 404

    def test_worker_sees_only_their_own_requests(self, client):
        admin = _admin_login(client)
        chris_entry, _ = self._seed_past_entry(client, admin)
        # Emanuel gets his own past entry too.
        last_week = date.fromordinal(weeks.week_start(date.today()).toordinal() - 7)
        client.put("/api/timesheet/week?direct=true", headers=_hdr(admin), json={
            "employee": "Emanuel", "week_start": last_week.isoformat(),
            "rows": [_row(job="Overhead", service_item="Shop Work", mon=2)],
        })
        eman_entry_id = client.get(
            f"/api/timesheet/week?employee=Emanuel&week_start={last_week.isoformat()}",
            headers=_hdr(admin),
        ).json()["rows"][0]["id"]

        # Chris files one.
        chris = _login(client)
        client.post("/api/timesheet/change-requests", headers=_hdr(chris), json={
            "entry_id": chris_entry, "reason": "chris", "tue": 4,
        })
        # Emanuel files one.
        emanuel = _login(client, name="Emanuel", pin="8018")
        client.post("/api/timesheet/change-requests", headers=_hdr(emanuel), json={
            "entry_id": eman_entry_id, "reason": "emanuel", "tue": 3,
        })

        chris_view = client.get("/api/timesheet/change-requests", headers=_hdr(chris)).json()
        assert [r["requester"] for r in chris_view["rows"]] == ["Chris"]

        # `admin` is Chris's own session with the ADMIN-LK padlock unlocked
        # (see _admin_login) -- a Timesheet-level elevation, not a stand-in
        # for the Hub owner. It still sees Chris's own request (same person),
        # but Emanuel's stays invisible to it: full cross-worker visibility
        # is the Hub Notifications page's job alone, gated by the separate
        # owner password, never something a Timesheet role grants.
        admin_view = client.get("/api/timesheet/change-requests", headers=_hdr(admin)).json()
        assert [r["requester"] for r in admin_view["rows"]] == ["Chris"]

    def test_admin_can_submit_change_request_for_another_worker(self, client):
        admin = _admin_login(client)
        chris_entry, week_start = self._seed_past_entry(client, admin)
        r = client.post("/api/timesheet/change-requests", headers=_hdr(admin), json={
            "entry_id": chris_entry,
            "employee": "Chris",
            "week_start": week_start,
            "reason": "Supervisor adjustment for shop inventory hours",
            "tue": 5.0,
            "job": "Overhead",
            "service_item": "Shop Work",
        })
        assert r.status_code == 201
        body = r.json()
        assert body["requester"] == "Chris"  # Admin user logged in as Chris
        assert body["employee"] == "Chris"
        assert body["status"] == "pending"

    def test_admin_can_request_new_line_and_delete_line(self, client):
        admin = _admin_login(client)
        chris_entry, week_start = self._seed_past_entry(client, admin)

        # 1. New line request
        r_add = client.post("/api/timesheet/change-requests", headers=_hdr(admin), json={
            "entry_id": "new-row-123",
            "employee": "Chris",
            "week_start": week_start,
            "action": "add",
            "job": "Men Of Nehemiah",
            "service_item": "Shop Work",
            "mon": 3.5,
            "reason": "Added missing project line",
        })
        assert r_add.status_code == 201
        assert r_add.json()["changes"]["action"] == "add"
        assert r_add.json()["employee"] == "Chris"

        # 2. Delete line request
        r_del = client.post("/api/timesheet/change-requests", headers=_hdr(admin), json={
            "entry_id": chris_entry,
            "employee": "Chris",
            "week_start": week_start,
            "action": "delete",
            "reason": "Duplicate line logged by mistake",
        })
        assert r_del.status_code == 201
        assert r_del.json()["changes"]["action"] == "delete"


class TestClockRoutes:
    """
    Punching takes a name and PIN every time and creates no session — the
    client's requirement, and what the workbook's Clock-In form did. A shop
    terminal parked on /timesheet/clock must never leave anyone signed in.
    """

    def test_punch_needs_no_session(self, client):
        r = client.post("/api/timesheet/clock",
                        json={"name": "Chris", "pin": "8026", "kind": "in"})
        assert r.status_code == 200
        assert timesheets.today_punch("Chris") is not None

    def test_punch_issues_no_token(self, client):
        r = client.post("/api/timesheet/clock",
                        json={"name": "Chris", "pin": "8026", "kind": "in"})
        assert "token" not in r.json()

    def test_punch_requires_the_right_pin(self, client):
        r = client.post("/api/timesheet/clock",
                        json={"name": "Chris", "pin": "0000", "kind": "in"})
        assert r.status_code == 401
        assert timesheets.today_punch("Chris") is None

    def test_punch_is_for_the_pin_holder_only(self, client):
        # Chris's PIN cannot punch Emanuel's clock: the name and the PIN must
        # belong to the same person, so there is no way to clock a mate in.
        r = client.post("/api/timesheet/clock",
                        json={"name": "Emanuel", "pin": "8026", "kind": "in"})
        assert r.status_code == 401
        assert timesheets.today_punch("Emanuel") is None

    def test_punch_is_rate_limited(self, client):
        for _ in range(auth.MAX_FAILURES):
            client.post("/api/timesheet/clock",
                        json={"name": "Chris", "pin": "0000", "kind": "in"})
        r = client.post("/api/timesheet/clock",
                        json={"name": "Chris", "pin": "8026", "kind": "in"})
        assert r.status_code == 429

    def test_no_lunch_is_honoured(self, client):
        client.post("/api/timesheet/clock",
                    json={"name": "Chris", "pin": "8026", "kind": "in"})
        r = client.post("/api/timesheet/clock",
                        json={"name": "Chris", "pin": "8026", "kind": "out", "no_lunch": True})
        assert r.status_code == 200

    def test_kind_is_validated(self, client):
        r = client.post("/api/timesheet/clock",
                        json={"name": "Chris", "pin": "8026", "kind": "sideways"})
        assert r.status_code == 422

    def test_reading_a_punch_still_needs_a_session(self, client):
        assert client.get("/api/timesheet/clock").status_code == 401


class TestSelfPunch:
    """
    /clock/self - a worker already signed in on the Timesheet page punching
    from inside that session, no PIN. Added 2026-09-17: the in-session
    "Clock in / out" button used to link out to the PIN-gated kiosk page,
    asking for a credential the worker had just used to open this page.
    /clock (PunchRequest, above) is unchanged and still PIN-gated - that one
    is the walk-up-to-a-shared-terminal path and must stay that way.
    """

    def test_needs_a_session_token(self, client):
        r = client.post("/api/timesheet/clock/self", json={"kind": "in"})
        assert r.status_code == 401

    def test_no_pin_needed_once_signed_in(self, client):
        token = _login(client)
        r = client.post("/api/timesheet/clock/self", headers=_hdr(token), json={"kind": "in"})
        assert r.status_code == 200
        assert timesheets.today_punch("Chris") is not None

    def test_always_punches_the_token_holders_own_clock(self, client):
        """
        Even an admin looking at someone else's week cannot punch that
        person's clock this way - there is no name in the request body to
        point at a colleague, unlike the PIN-gated /clock.
        """
        token = _admin_login(client, "Chris", "8026")
        r = client.post("/api/timesheet/clock/self", headers=_hdr(token), json={"kind": "in"})
        assert r.status_code == 200
        assert timesheets.today_punch("Chris") is not None
        assert timesheets.today_punch("Emanuel") is None

    def test_issues_no_new_token(self, client):
        token = _login(client)
        r = client.post("/api/timesheet/clock/self", headers=_hdr(token), json={"kind": "in"})
        assert "token" not in r.json()

    def test_kind_is_validated(self, client):
        token = _login(client)
        r = client.post("/api/timesheet/clock/self", headers=_hdr(token),
                        json={"kind": "sideways"})
        assert r.status_code == 422

    def test_no_lunch_is_honoured(self, client):
        token = _login(client)
        client.post("/api/timesheet/clock/self", headers=_hdr(token), json={"kind": "in"})
        r = client.post("/api/timesheet/clock/self", headers=_hdr(token),
                        json={"kind": "out", "no_lunch": True})
        assert r.status_code == 200


class TestPage:
    def test_the_page_renders(self, client):
        r = client.get("/timesheet")
        assert r.status_code == 200
        assert "Timesheet" in r.text
        assert "/api/timesheet" in r.text

    def test_the_page_opens_in_timesheet_mode(self, client):
        assert 'const INITIAL_MODE = "timesheet";' in client.get("/timesheet").text

    def test_the_clock_page_opens_in_clock_mode(self, client):
        r = client.get("/timesheet/clock")
        assert r.status_code == 200
        assert 'const INITIAL_MODE = "clock";' in r.text

    def test_the_page_actually_applies_the_mode(self, client):
        # Regression: the server sent INITIAL_MODE = "clock" correctly while
        # the script that reads it had failed to land, so /timesheet/clock
        # opened on the sign-in form. Asserting the constant alone missed it.
        page = client.get("/timesheet/clock").text
        assert "function setMode(" in page
        assert "setMode(INITIAL_MODE);" in page

    def test_the_clock_screen_has_its_controls(self, client):
        page = client.get("/timesheet/clock").text
        for element in ('id="clockActions"', 'id="btnClockIn"',
                        'id="btnClockOut"', 'id="chkNoLunch"'):
            assert element in page, element

    def test_the_clock_page_discards_any_session(self, client):
        # A terminal parked on the clock must hold nothing, including a token
        # left behind by whoever last used the tab for a timesheet.
        page = client.get("/timesheet/clock").text
        assert 'if (INITIAL_MODE === "clock") store.token = null;' in page

    def test_the_page_never_opens_a_dialog(self, client):
        # confirm()/prompt()/alert() block a shop terminal until someone clicks
        # them, and where dialogs are suppressed the message is lost entirely —
        # which is how a broken report once stayed invisible. Comments naming
        # them are fine; calls are not.
        page = client.get("/timesheet").text
        code = [
            line for line in page.splitlines() if not line.lstrip().startswith("//")
        ]
        for call in ("confirm(", "prompt(", "alert("):
            assert not any(call in line for line in code), call

    def test_the_recall_form_replaced_its_prompts(self, client):
        page = client.get("/timesheet").text
        for element in ('id="recallModal"', 'id="recallDay"', 'id="recallHours"'):
            assert element in page, element

    def test_the_page_carries_no_control_characters(self, client):
        # A literal NUL had once been written into the served HTML.
        assert chr(0) not in client.get("/timesheet").text


class TestSessionSecret:
    def test_concurrent_first_use_agrees_on_one_key(self, db):
        """
        A token minted while other threads are also touching the key must still
        verify. Regression: the secret used to be read-then-write, so parallel
        cold-start requests each minted their own and the last write invalidated
        every token already handed out.
        """
        import threading

        tokens, errors = [], []

        def mint():
            try:
                tokens.append(auth.make_token("Chris"))
            except Exception as exc:  # pragma: no cover - surfaced via `errors`
                errors.append(exc)

        threads = [threading.Thread(target=mint) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert len(tokens) == 8
        # Every token stays valid, which is only true if one key won outright.
        assert all(auth.read_token(t) == {"name": "Chris", "role": "employee"} for t in tokens)

    def test_a_token_survives_a_reconnect(self, db):
        token = auth.make_token("Chris")
        assert auth.read_token(token) is not None
        assert auth.read_token(token) is not None


class TestReferenceNormalisation:
    """
    The client's spec: the Job list is the project list plus exactly three
    buckets — Administrative, Overhead, Time Off — and the Service Item list
    is fixed, in sequence. The workbook satisfied neither.
    """

    @pytest.fixture()
    def messy(self, db):
        """The workbook's shape: each bucket twice, and hours on both halves."""
        conn = tdb.get_connection(db)
        with conn:
            conn.executemany(
                "INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) "
                "VALUES (?,?,?,?,?,1)",
                [
                    (21, "Overhead", "Overhead", "Overhead: Overhead", "OVHD"),
                    (22, "Administrative", "Administrative",
                     "Administrative: Administrative", "ADM"),
                    (23, "Paid Time", "Paid Time", "Paid Time: Paid Time", "PTO"),
                ],
            )
            conn.executemany(
                "INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) "
                "VALUES (?,?,?,?,?,1)",
                [(2, "D&M Fabrications, Inc.", "Administrative",
                  "D&M Fabrications, Inc.: Administrative", "ADM")],
            )
            for i, (job, hours) in enumerate([("Time Off", 8), ("Paid Time", 4)]):
                conn.execute(
                    "INSERT INTO entries (id, employee, job, service_item, notes, "
                    "sun, mon, tue, wed, thu, fri, sat, total, week_start, week_no, "
                    "year, status, created_at, updated_at) "
                    "VALUES (?,?,?,?,'',0,?,0,0,0,0,0,?,'2026-07-05',28,2026,'','x','x')",
                    (f"ZZ{i}", "Chris", job, "P.T.O.", hours, hours),
                )
        conn.close()
        return db

    def test_buckets_collapse_to_one_entry_each(self, messy):
        from Timesheet import import_workbook as importer

        conn = tdb.get_connection(messy)
        with conn:
            importer._merge_duplicate_special_jobs(conn)
        names = [r["job_name"] for r in conn.execute(
            "SELECT job_name FROM jobs WHERE type <> 'FAB' ORDER BY job_name")]
        conn.close()
        assert names == ["Administrative", "Overhead", "Time Off"]

    def test_paid_time_hours_move_onto_time_off(self, messy):
        from Timesheet import import_workbook as importer

        conn = tdb.get_connection(messy)
        with conn:
            moved = importer._merge_duplicate_special_jobs(conn)
        rows = dict(conn.execute(
            "SELECT job, SUM(total) FROM entries GROUP BY job").fetchall())
        conn.close()
        assert moved == 1
        assert "Paid Time" not in rows
        assert rows["Time Off"] == 12          # the 8 it had plus the 4 rebadged

    def test_the_surviving_label_drops_the_customer_prefix(self, messy):
        from Timesheet import import_workbook as importer

        conn = tdb.get_connection(messy)
        with conn:
            importer._merge_duplicate_special_jobs(conn)
        labels = [r["customer_job"] for r in conn.execute(
            "SELECT customer_job FROM jobs WHERE type <> 'FAB' ORDER BY job_name")]
        conn.close()
        assert labels == ["Administrative", "Overhead", "Time Off"]

    def test_merging_is_idempotent(self, messy):
        from Timesheet import import_workbook as importer

        conn = tdb.get_connection(messy)
        with conn:
            importer._merge_duplicate_special_jobs(conn)
        with conn:
            again = importer._merge_duplicate_special_jobs(conn)
        count = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE type <> 'FAB'").fetchone()[0]
        conn.close()
        assert again == 0 and count == 3

    def test_fab_items_follow_shop_sequence(self, db):
        from Timesheet import import_workbook as importer

        conn = tdb.get_connection(db)
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO service_items (type, item, position) VALUES ('FAB',?,0)",
                [(i,) for i in importer._FAB_SEQUENCE],
            )
            importer._resequence_fab_items(conn)
        order = [r["item"] for r in conn.execute(
            "SELECT item FROM service_items WHERE type='FAB' ORDER BY position")]
        conn.close()
        assert order == list(importer._FAB_SEQUENCE)
        # And it is the order the Job Hours report already used, so the picker
        # and the report columns now read the same way down the page.
        assert order == list(reports.TASK_COLUMNS)

    def test_an_unknown_item_sorts_after_the_known_sequence(self, db):
        from Timesheet import import_workbook as importer

        conn = tdb.get_connection(db)
        with conn:
            conn.execute("DELETE FROM service_items WHERE type='FAB'")
            conn.executemany(
                "INSERT INTO service_items (type, item, position) VALUES ('FAB',?,0)",
                [("Cutting",), ("Powder Coating",)],
            )
            importer._resequence_fab_items(conn)
        order = [r["item"] for r in conn.execute(
            "SELECT item FROM service_items WHERE type='FAB' ORDER BY position")]
        conn.close()
        assert order == ["Cutting", "Powder Coating"]


class TestReportAuthorization:
    """
    Job costing and project status describe the business, not the person
    looking at them. They were reachable by any signed-in worker, so hiding
    the tabs would have left the data one URL away.
    """

    SHOP_WIDE = (
        "/api/timesheet/reports/job-hours",
        "/api/timesheet/reports/project-status",
        "/api/timesheet/reports/job-employee-hours?job=Men%20Of%20Nehemiah",
    )

    def test_worker_cannot_read_shop_wide_reports(self, client):
        token = _login(client)
        for url in self.SHOP_WIDE:
            r = client.get(url, headers=_hdr(token))
            assert r.status_code == 403, f"{url} leaked to a worker: {r.status_code}"

    def test_admin_can_read_shop_wide_reports(self, client):
        token = _admin_login(client)
        for url in self.SHOP_WIDE:
            assert client.get(url, headers=_hdr(token)).status_code == 200, url

    @staticmethod
    def _log_hours_for_two_people(client):
        """The fixture seeds no entries, so give two employees a week each."""
        this_week = weeks.week_start(date.today()).isoformat()
        for name, pin in (("Chris", "8026"), ("Emanuel", "8018")):
            token = _login(client, name, pin)
            r = client.put("/api/timesheet/week", headers=_hdr(token), json={
                "employee": name,
                "week_start": this_week,
                "rows": [_row(job="Overhead", service_item="Shop Work", mon=8)],
            })
            assert r.status_code == 200, r.text

    def test_employee_hours_shows_a_worker_only_their_own(self, client):
        self._log_hours_for_two_people(client)
        rows = client.get("/api/timesheet/reports/employee-hours",
                          headers=_hdr(_login(client))).json()["rows"]
        assert rows, "Chris should have hours after the setup above"
        # Emanuel logged hours in the same week and must not appear.
        assert {r["employee"] for r in rows} == {"Chris"}

    def test_employee_hours_shows_an_admin_everyone(self, client):
        self._log_hours_for_two_people(client)
        rows = client.get("/api/timesheet/reports/employee-hours",
                          headers=_hdr(_admin_login(client))).json()["rows"]
        assert {r["employee"] for r in rows} == {"Chris", "Emanuel"}

    def test_employee_hours_response_is_wrapped_like_every_other_report(self, client):
        """
        Regression: this endpoint returned a bare array while every sibling
        report ({"rows": [...]}) does not - the frontend's `data.rows` was
        always undefined, and "My hours" failed for every worker with
        "Cannot read properties of undefined (reading 'length')".
        """
        body = client.get("/api/timesheet/reports/employee-hours",
                          headers=_hdr(_login(client))).json()
        assert isinstance(body, dict) and "rows" in body
