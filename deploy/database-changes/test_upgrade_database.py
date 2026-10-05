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
