"""
Tests for upgrade_database.py.

Hermetic tests cover the pure logic and the safety rails (lock refusal, backup
and automatic rollback). The end-to-end test needs a real .accdb: point
HUB_TEST_ACCDB at a COPY of the client's DBMS_be.accdb to enable it.

    python -m pytest deploy/database-changes -q
"""
import os
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent))

import upgrade_database as up  # noqa: E402


# ── Excel week numbering must agree with the Hub's own ──────────────────────

def test_week_numbers_match_the_hubs_timesheet_module():
    from Timesheet import weeks
    d = date(2019, 12, 29)
    while d < date(2028, 1, 1):
        assert up.week_number(d) == weeks.week_number(d), d
        d = date.fromordinal(d.toordinal() + 1)


def test_week_number_is_excel_weeknum_not_iso():
    # The convention already in the client's rows: 2023-02-12 is week 7, not ISO 6.
    assert up.week_number(date(2023, 2, 12)) == 7
    assert up.week_number(date(2023, 2, 19)) == 8


def test_week_key_format():
    assert up.week_key(2043, datetime(2023, 2, 5)) == "2043_23_6"


def test_week_start_is_the_sunday():
    assert up.week_start(date(2026, 9, 30)) == date(2026, 9, 27)
    assert up.week_start(date(2026, 9, 27)) == date(2026, 9, 27)


# ── classification of T_TimeSheetList rows ──────────────────────────────────

class R:
    def __init__(self, ID, key=None, emp=None, start=None, notes=None):
        self.ID, self.EmpID_YY_WK, self.Employee_ID = ID, key, emp
        self.Wk_St_Date, self.Notes = start, notes


def test_classify_sorts_rows_without_ever_guessing():
    rows = [
        R(1, key="10_23_6"), R(2, key="10_23_6"),          # duplicate key
        R(3, emp=10, start=datetime(2023, 2, 5)),          # repairable
        R(4),                                              # empty
        R(5, emp=10),                                      # partial: needs review
        R(6, notes="keep me"),                             # notes only: needs review
    ]
    repairable, empty, review, dups = up._classify(rows)
    assert [r.ID for r in repairable] == [3]
    assert [r.ID for r in empty] == [4]
    assert sorted(r.ID for r in review) == [5, 6]
    assert list(dups) == ["10_23_6"]


# ── preflight ───────────────────────────────────────────────────────────────

def test_apply_refuses_a_database_that_is_open(tmp_path, monkeypatch):
    db = tmp_path / "DBMS_be.accdb"
    db.write_bytes(b"x" * 1000)
    (tmp_path / "DBMS_be.laccdb").write_bytes(b"y" * 128)
    monkeypatch.setattr(up.pyodbc, "drivers", lambda: [up.DRIVER])
    problems = up.preflight(db, apply=True)
    assert any("open" in p for p in problems)


def test_dry_run_only_warns_about_an_open_database(tmp_path, monkeypatch):
    db = tmp_path / "DBMS_be.accdb"
    db.write_bytes(b"x" * 1000)
    (tmp_path / "DBMS_be.laccdb").write_bytes(b"y" * 128)
    monkeypatch.setattr(up.pyodbc, "drivers", lambda: [up.DRIVER])
    monkeypatch.setattr(up, "connect", lambda p: type("C", (), {"close": lambda s: None})())
    assert up.preflight(db, apply=False) == []


def test_missing_file_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(up.pyodbc, "drivers", lambda: [up.DRIVER])
    assert any("not found" in p for p in up.preflight(tmp_path / "nope.accdb", apply=True))


# ── backup + automatic rollback ─────────────────────────────────────────────

def test_a_failing_step_restores_the_original_and_keeps_the_backup(tmp_path, monkeypatch, capsys):
    db = tmp_path / "DBMS_be.accdb"
    original = b"ORIGINAL-DATABASE-BYTES" * 100
    db.write_bytes(original)
    monkeypatch.setattr(up, "preflight", lambda d, a: [])

    class Conn:
        def close(self):
            pass

    monkeypatch.setattr(up, "connect", lambda p: Conn())

    def half_done_then_boom(conn, apply, ctx):
        db.write_bytes(b"HALF-CHANGED")          # the step got partway through
        raise RuntimeError("Access rejected the change")

    monkeypatch.setattr(up, "STEPS", [half_done_then_boom])
    code = up.main(["--db", str(db), "--apply", "--yes", "--report-dir", str(tmp_path / "r")])

    assert code == 1
    assert db.read_bytes() == original, "database must be restored byte-for-byte"
    backups = list(tmp_path.glob("DBMS_be.backup-*.accdb"))
    assert len(backups) == 1 and backups[0].read_bytes() == original
    assert list((tmp_path / "r").glob("upgrade-report-*.txt"))


def test_success_requires_the_verification_pass_to_find_nothing_left(tmp_path, monkeypatch):
    db = tmp_path / "DBMS_be.accdb"
    original = b"DB" * 500
    db.write_bytes(original)
    monkeypatch.setattr(up, "preflight", lambda d, a: [])
    monkeypatch.setattr(up, "connect", lambda p: type("C", (), {"close": lambda s: None})())
    calls = []

    def never_converges(conn, apply, ctx):
        calls.append(apply)
        return 1                                   # always still "pending"

    monkeypatch.setattr(up, "STEPS", [never_converges])
    code = up.main(["--db", str(db), "--apply", "--yes", "--report-dir", str(tmp_path / "r")])
    assert code == 1 and calls == [True, False]    # applied, verified, failed, rolled back
    assert db.read_bytes() == original


def test_dry_run_changes_nothing_and_signals_pending(tmp_path, monkeypatch):
    db = tmp_path / "DBMS_be.accdb"
    db.write_bytes(b"DB" * 500)
    before = db.read_bytes()
    monkeypatch.setattr(up, "preflight", lambda d, a: [])
    monkeypatch.setattr(up, "connect", lambda p: type("C", (), {"close": lambda s: None})())
    monkeypatch.setattr(up, "STEPS", [lambda conn, apply, ctx: (0 if apply else 3)])
    assert up.main(["--db", str(db), "--report-dir", str(tmp_path / "r")]) == 3
    assert db.read_bytes() == before
    assert not list(tmp_path.glob("*.backup-*"))


# ── end to end, opt-in: needs a real .accdb copy ────────────────────────────

REAL = os.environ.get("HUB_TEST_ACCDB")


@pytest.mark.skipif(not REAL, reason="set HUB_TEST_ACCDB to a COPY of the client's DBMS_be.accdb")
def test_end_to_end_upgrade_is_complete_and_idempotent(tmp_path):
    db = tmp_path / "client.accdb"
    shutil.copy2(REAL, db)
    rdir = str(tmp_path / "r")

    assert up.main(["--db", str(db), "--report-dir", rdir]) in (0, 3)          # dry run
    assert up.main(["--db", str(db), "--apply", "--yes", "--report-dir", rdir]) == 0
    assert up.main(["--db", str(db), "--report-dir", rdir]) == 0               # nothing pending

    conn = up.connect(db)
    try:
        assert up.col_info(conn, "T_TimeSheetDetails")["Time_Monday"][0] == "DOUBLE"
        assert "Status" in up.col_info(conn, "T_TimeSheetDetails")
        assert up.col_info(conn, "T_AppUsers")["Access"][1] >= 20
        assert up.index_exists(conn, "T_TimeSheetList", "idx_tsl_key")
    finally:
        conn.close()


# ── time off: names, seed, and the real thing ───────────────────────────────

EMPLOYEES = {
    8: ("Frank", "Trevino"), 2044: ("James", "Dick"), 2046: ("Joyce", "Mielcarek"),
    4438: ("Emanuel", "Ivy"), 5074: ("Chris", ""), 5077: ("Jordon", ""),
    2051: ("David", "Ledesma"), 2052: ("David", "Unzueta"), 9001: ("Dan", ""), 9002: ("Danny", ""),
}


def test_a_tracker_name_resolves_by_first_and_last_ignoring_the_middle_initial():
    assert up.resolve_contact(EMPLOYEES, "Emanuel H Ivy") == 4438
    assert up.resolve_contact(EMPLOYEES, "frank  TREVINO") == 8


def test_a_contact_with_no_last_name_yet_matches_the_longer_tracker_first_name():
    assert up.resolve_contact(EMPLOYEES, "Christopher Lentowski") == 5074


def test_the_hubs_own_alias_maps_jordan_to_jordon():
    assert up.resolve_contact(EMPLOYEES, "Jordan Ferrel") is None
    assert up.resolve_contact(EMPLOYEES, "Jordan Ferrel", {"Jordon": "Jordan Ferrel"}) == 5077


def test_nothing_is_guessed_when_a_name_is_ambiguous_or_unknown():
    assert up.resolve_contact(EMPLOYEES, "David Smith") is None           # two Davids, neither Smith
    two = {1: ("Chris", ""), 2: ("Christ", "")}                            # both are a prefix of Christopher
    assert up.resolve_contact(two, "Christopher Lentowski") is None
    assert up.resolve_contact(EMPLOYEES, "Nobody Here") is None
    assert up.resolve_contact(EMPLOYEES, "") is None


def test_the_bundled_seed_is_complete_and_uses_only_known_labels():
    from timeoff_seed_data import SEED as seed
    assert len(seed["staff"]) == 6 and len(seed["absences"]) == 61
    assert {a["approval"] for a in seed["absences"]} <= set(up.TIMEOFF_ABSENCE_TYPES)
    kinds = {(a["kind"] or "").strip().lower() for a in seed["absences"]}
    assert kinds <= set(up._SEED_KIND), kinds - set(up._SEED_KIND)
    assert all(float(a["hours"]) > 0 for a in seed["absences"])


def test_the_schema_version_was_bumped_so_existing_installs_pick_up_the_time_off_tables():
    assert up.SCHEMA_VERSION >= 2
    assert up.step_timeoff_tables in up.STEPS and up.step_timeoff_history in up.STEPS
    assert up.TIMEOFF_LOG == "T_Timeoff_logs"


@pytest.mark.skipif(not REAL, reason="set HUB_TEST_ACCDB to a COPY of the client's DBMS_be.accdb")
def test_end_to_end_time_off_tables_rows_and_integrity(tmp_path):
    db = tmp_path / "client.accdb"
    shutil.copy2(REAL, db)
    rdir = str(tmp_path / "r")
    assert up.main(["--db", str(db), "--apply", "--yes", "--report-dir", rdir]) == 0
    assert up.main(["--db", str(db), "--report-dir", rdir]) == 0                 # idempotent
    conn = up.connect(db)
    try:
        cur = conn.cursor()
        assert {"Joining Date", "Probation Days"} <= set(up.col_info(conn, "T_Contacts"))
        assert cur.execute("SELECT COUNT(*) FROM T_Timeoff_logs").fetchval() == 61
        assert [r[0] for r in cur.execute("SELECT AbsenceType FROM T_Timeoff_AbsenceType ORDER BY ID")] == ["Approved", "Partial Day"]
        assert [r[0] for r in cur.execute("SELECT TimeoffType FROM T_Timeoff_Type ORDER BY ID")] == ["PTO", "Sick", "Autho. Absence", "Unpaid"]
        # every row belongs to a real Employee contact
        assert cur.execute("SELECT COUNT(*) FROM T_Timeoff_logs AS l LEFT JOIN T_Contacts AS c ON l.Employee_ID = c.ID "
                           "WHERE c.ID IS NULL").fetchval() == 0
        # integrity is enforced: a log for a contact that does not exist is refused
        with pytest.raises(up.pyodbc.Error):
            cur.execute("INSERT INTO T_Timeoff_logs (Employee_ID, Timeoff_Date) VALUES (-1, ?)", (datetime(2026, 1, 1),))
    finally:
        conn.close()
    # a second import does not duplicate the history (the tool refuses to run while the file is open,
    # so the connection above is closed first)
    assert up.main(["--db", str(db), "--apply", "--yes", "--report-dir", rdir]) == 0
    conn = up.connect(db)
    try:
        assert conn.cursor().execute("SELECT COUNT(*) FROM T_Timeoff_logs").fetchval() == 61
    finally:
        conn.close()


def test_the_approval_status_lookup_and_columns_are_part_of_the_time_off_schema():
    assert up.SCHEMA_VERSION >= 5
    assert up.TIMEOFF_STATUSES == ("Pending", "Approved", "Declined", "Revoked")
    assert [c for c, _ in up.TIMEOFF_STATUS_COLUMNS] == ["ApprovalStatus_ID", "ApprovalDate", "Approved_by"]
    assert up.step_timeoff_status in up.STEPS
    assert up.STEPS.index(up.step_timeoff_status) > up.STEPS.index(up.step_timeoff_history)


@pytest.mark.skipif(not REAL, reason="set HUB_TEST_ACCDB to a COPY of the client's DBMS_be.accdb")
def test_end_to_end_approval_columns_backfill_and_upgrade_from_the_previous_version(tmp_path):
    db = tmp_path / "client.accdb"
    shutil.copy2(REAL, db)
    rdir = str(tmp_path / "r")
    assert up.main(["--db", str(db), "--apply", "--yes", "--report-dir", rdir]) == 0
    conn = up.connect(db)
    try:
        cur = conn.cursor()
        assert {"ApprovalStatus_ID", "ApprovalDate", "Approved_by"} <= set(up.col_info(conn, "T_Timeoff_logs"))
        # fixed IDs: 1 Pending, 2 Approved, 3 Declined
        assert [tuple(r) for r in cur.execute("SELECT ID, ApprovalStatus FROM T_Timeoff_ApprovalStatus ORDER BY ID")] == \
            [(1, "Pending"), (2, "Approved"), (3, "Declined")]
        assert cur.execute("SELECT COUNT(*) FROM T_Timeoff_logs WHERE ApprovalStatus_ID IS NULL").fetchval() == 0
        assert cur.execute("SELECT COUNT(*) FROM T_Timeoff_logs AS l INNER JOIN T_Timeoff_ApprovalStatus AS s "
                           "ON l.ApprovalStatus_ID = s.ID WHERE s.ApprovalStatus = 'Approved'").fetchval() == 61
        assert cur.execute("SELECT COUNT(*) FROM T_Timeoff_logs WHERE ApprovalDate IS NOT NULL").fetchval() == 0
        # a status that is not in the list is refused
        with pytest.raises(up.pyodbc.Error):
            cur.execute("INSERT INTO T_Timeoff_logs (Employee_ID, Timeoff_Date, ApprovalStatus_ID) "
                        "SELECT TOP 1 ID, ?, 99 FROM T_Contacts", (datetime(2026, 1, 1),))
    finally:
        conn.close()


def test_pto_balances_and_policy_live_in_access_and_are_seeded_from_the_tracker():
    assert up.SCHEMA_VERSION >= 5 and up.step_timeoff_balances in up.STEPS
    assert up.STEPS.index(up.step_timeoff_balances) > up.STEPS.index(up.step_timeoff_status)
    names = [r[0] for r in up.TIMEOFF_POLICY_ROWS]
    assert {"PTO_Hours_Per_Year_Of_Service", "PTO_Cap_Hours", "Sick_Hours_Per_Year", "Sick_Wait_Days",
            "Carry_Forward_Cap_Hours", "Approver_Name"} <= set(names)
    assert dict((r[0], r[1]) for r in up.TIMEOFF_POLICY_ROWS)["Carry_Forward_Cap_Hours"] is None     # no limit until set
    import timeoff_seed_data
    seed = timeoff_seed_data.SEED
    assert len(seed["staff"]) == 6 and all({"carry_over", "hours_worked", "prior_years"} <= set(s) for s in seed["staff"])
    assert {"Request_ID"} == {c for c, _ in up.TIMEOFF_LOG_EXTRA_COLUMNS}


def test_email_alert_rules_and_templates_get_access_tables_created_empty():
    assert up.SCHEMA_VERSION >= 6 and up.step_email_settings in up.STEPS
    assert up.STEPS.index(up.step_email_settings) < up.STEPS.index(up.step_schema_version)
    assert (up.EMAIL_RULES, up.EMAIL_TEMPLATES) == ("T_Email_AlertRules", "T_Email_Templates")
    assert (up.EMAIL_MAILBOXES, up.EMAIL_SETTINGS) == ("T_Email_Mailboxes", "T_Email_Settings")
    assert up.HUB_SETTINGS == "T_Hub_Settings" and up.EMAIL_OUTBOX == "T_Email_Outbox" and up.EMAIL_SECRETS == "T_Email_Secrets"


def test_follow_up_schedules_and_settings_get_access_tables_created_empty():
    assert up.SCHEMA_VERSION >= 7 and up.step_followup_schedules in up.STEPS
    assert up.STEPS.index(up.step_followup_schedules) < up.STEPS.index(up.step_schema_version)
    assert (up.FOLLOWUP_SCHEDULES, up.FOLLOWUP_SETTINGS, up.FOLLOWUP_LOG) == (
        "T_Followup_Schedules", "T_Followup_Settings", "T_Followup_SendLog")


def test_weekly_timesheet_signoff_gets_an_access_table():
    assert up.SCHEMA_VERSION >= 8 and up.step_timesheet_weeks in up.STEPS
    assert up.STEPS.index(up.step_timesheet_weeks) < up.STEPS.index(up.step_schema_version)
    assert up.TIMESHEET_WEEKS == "T_Timesheet_Weeks"


def test_timesheet_access_levels_get_access_tables():
    assert up.SCHEMA_VERSION >= 9 and up.step_timesheet_access in up.STEPS
    assert up.STEPS.index(up.step_timesheet_access) < up.STEPS.index(up.step_schema_version)
    assert (up.ACCESS_ROLES, up.ACCESS_USERS) == ("T_Timesheet_AccessRoles", "T_Timesheet_AccessUsers")


def test_contact_documents_get_an_access_table():
    assert up.SCHEMA_VERSION >= 11 and up.step_contact_documents in up.STEPS
    assert up.STEPS.index(up.step_contact_documents) < up.STEPS.index(up.step_schema_version)
    assert up.CONTACT_DOCS == "T_ContactDocAttachments"


class _FakeCur:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, *a):
        self.conn.sql.append(sql)
        return self


class _FakeConn:
    def __init__(self):
        self.sql = []

    def cursor(self):
        return _FakeCur(self)


def test_contact_documents_step_creates_the_table_once_and_only_when_missing(monkeypatch):
    conn = _FakeConn()
    monkeypatch.setattr(up, "table_exists", lambda c, t: False)
    assert up.step_contact_documents(conn, False, None) == 1 and conn.sql == []      # dry run changes nothing
    assert up.step_contact_documents(conn, True, None) == 1
    assert "CREATE TABLE [T_ContactDocAttachments]" in conn.sql[0]
    for col in ("Contact_ID", "FileName", "FilePath", "DateAdded", "AddedBy"):
        assert col in conn.sql[0]
    assert "COUNTER" in conn.sql[0] and "CREATE INDEX" in conn.sql[1] and "(Contact_ID)" in conn.sql[1]
    conn2 = _FakeConn()
    monkeypatch.setattr(up, "table_exists", lambda c, t: True)
    assert up.step_contact_documents(conn2, True, None) == 0 and conn2.sql == []


@pytest.mark.skipif(not REAL, reason="set HUB_TEST_ACCDB to a COPY of the client's DBMS_be.accdb")
def test_end_to_end_contact_documents_table(tmp_path):
    db = tmp_path / "client.accdb"
    shutil.copy2(REAL, db)
    rdir = str(tmp_path / "r")
    assert up.main(["--db", str(db), "--apply", "--yes", "--report-dir", rdir]) == 0
    conn = up.connect(db)
    try:
        cols = up.col_info(conn, "T_ContactDocAttachments")
        assert {"ID", "Contact_ID", "FileName", "FilePath", "DateAdded", "AddedBy"} <= set(cols)
        assert up.index_exists(conn, "T_ContactDocAttachments", "idx_T_ContactDocAttachments_contact")
    finally:
        conn.close()
