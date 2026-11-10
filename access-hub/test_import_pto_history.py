"""
Tests for tools/import_pto_history.py. No Access database is touched: a fake in-memory backend stands in for it, and the
workbook is generated with openpyxl in the same shape as the company's PTO Tracker.
"""
from __future__ import annotations

import csv
import importlib.util
import sys
from datetime import date, datetime
from pathlib import Path

import openpyxl
import pytest

_spec = importlib.util.spec_from_file_location("import_pto_history", Path(__file__).parent / "tools" / "import_pto_history.py")
imp = importlib.util.module_from_spec(_spec)
sys.modules["import_pto_history"] = imp
_spec.loader.exec_module(imp)

TODAY = date(2026, 11, 7)
NOW = datetime(2026, 11, 7, 12, 0, 0)

EMPLOYEES = [
    {"id": 8, "first": "Frank", "middle": "C", "last": "Trevino"},
    {"id": 26, "first": "Daniel", "middle": "R", "last": "Jessop"},
    {"id": 2043, "first": "Hector", "middle": "I", "last": "Hernandez"},
    {"id": 2050, "first": "Sergio", "middle": "", "last": "Hernandez"},
    {"id": 2048, "first": "Trevor", "middle": "", "last": "Parks Jr"},
    {"id": 3754, "first": "Chris", "middle": "", "last": ""},
    {"id": 3755, "first": "Emanuel", "middle": "", "last": ""},
    {"id": 3770, "first": "Jordon", "middle": "", "last": ""},
    {"id": 1788, "first": "Brian", "middle": "A", "last": "Hennessy"},
    {"id": 1789, "first": "Brian", "middle": "A", "last": "Hennessy"},
]
LOOKUPS = {"type": {"PTO": 1, "Sick": 2, "Autho. Absence": 3, "Unpaid": 4},
           "absence": {"Approved": 1, "Partial Day": 2},
           "status": {"Pending": 1, "Approved": 2, "Declined": 3, "Revoked": 4}}


class FakeBackend:
    """The Backend interface held in memory."""

    def __init__(self, existing=None, problems=None, fail_insert=False, lie_about_count=False):
        self.rows = [dict(r) for r in (existing or [])]
        self.problems = problems or []
        self.fail_insert, self.lie = fail_insert, lie_about_count
        self.insert_calls = 0
        self.closed = False
        self.writable = None

    def close(self):
        self.closed = True

    def check_schema(self):
        return list(self.problems)

    def employees(self):
        return [dict(e) for e in EMPLOYEES]

    def lookups(self):
        return {k: dict(v) for k, v in LOOKUPS.items()}

    def existing(self):
        return [{"employee_id": r["employee_id"], "day": r["day"], "type_id": r["type_id"], "hours": r["hours"],
                 "modified_by": r.get("modified_by", "")} for r in self.rows]

    def max_request_id(self):
        return max([r.get("request_id") or 0 for r in self.rows] + [0])

    def counts(self):
        return {"total": len(self.rows), "marked": sum(1 for r in self.rows if r.get("modified_by") == imp.MARKER)}

    def insert(self, rows):
        self.insert_calls += 1
        if self.fail_insert:
            raise RuntimeError("disk full")
        for r in rows:
            self.rows.append({**r, "modified_by": imp.MARKER})
        c = self.counts()
        return {"total": c["total"] - 1, "marked": c["marked"]} if self.lie else c

    def delete_marked(self):
        self.rows = [r for r in self.rows if r.get("modified_by") != imp.MARKER]
        return self.counts()


def make_workbook(tmp_path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "2022 PTO Log"
    ws.append(["#", "Employee", "PTO Type", "Date", "Hours", "Column1", None, "Employee", "PTO", "Sick"])
    ws.append([None, "Daniel Jessop", "Sick", datetime(2022, 12, 1), 8, None, None, "Daniel Jessop", 0, 16])
    ws.append([None, "Daniel Jessop", "Autho. Absence", datetime(2022, 11, 23), 3])
    ws2 = wb.create_sheet("2024 Absence Log")
    ws2.append(["#", "Employee", "Abscent Type", "PTO Type", "Date", "Hours", "Notes", None, "Employee", "PTO"])
    ws2.append([None, "Frank Trevino", "Approved", "PTO", datetime(2024, 3, 4), 8, None, None, "Frank Trevino", 5])
    ws2.append([None, "Frank Trevino", "Partial Day", None, datetime(2024, 3, 5), 3, "left early"])
    ws2.append([None, "Frank Trevino", "Not Approved", "PTO", datetime(2024, 3, 6), 8])
    ws2.append([None, "Hector Hernandez", "Sick", None, datetime(2024, 4, 1), 8])
    ws2.append([None, "Hector Hernandez", "Approved", "Holiday", datetime(2024, 7, 4), 8, "Holiday"])
    ws2.append([None, "Hector Hernandez", "Approved", "PTO", datetime(2024, 8, 5), 8])
    ws2.append([None, "Hector Hernandez", "Approved", "PTO", datetime(2024, 8, 5), 8])          # exact duplicate row
    ws2.append([None, "Trevor Parks Jr", "Approved", "PTO", datetime(2024, 9, 2), 4])
    ws2.append([None, "Frank Costello", "Approved", "PTO", datetime(2024, 9, 3), 8])          # nobody in Access
    ws2.append([None, "Frank Trevino", "Approved", "PTO", "not a date", 8])
    ws3 = wb.create_sheet("2026 Absence Log")
    ws3.append(["#", "Employee", "Abscent Type", "PTO Type", "Date", "Hours", "Notes"])
    ws3.append([None, "Emanuel H Ivy", "Approved", "Autho. Absence", datetime(2025, 12, 31), 3])
    ws3.append([None, "Christopher Lentowski", "Approved", "PTO", datetime(2026, 2, 2), 8])
    ws3.append([None, "Jordan Ferrel", "Approved", "PTO", datetime(2025, 6, 2), 2])
    wb.create_sheet("2026 PTO Calc").append(["Employee", "x"])
    p = tmp_path / "PTO Tracker.xlsx"
    wb.save(p)
    return p


@pytest.fixture
def wbpath(tmp_path):
    return make_workbook(tmp_path)


def run(tmp_path, wbpath, backend, *extra, db=None, live=None, now=NOW):
    args = ["--workbook", str(wbpath), "--access-db", str(db or tmp_path / "scratch.accdb"), "--preview", str(tmp_path / "prev.md"), *extra]
    holder = {}

    def factory(path, writable):
        backend.writable = writable
        holder["b"] = backend
        return backend
    code = imp.run(args, backend_factory=factory, today=TODAY, now=now, configured_live=live if live is not None else [])
    return code


# ── the workbook ────────────────────────────────────────────────────────────

def test_reads_both_sheet_shapes_and_ignores_side_tables(wbpath):
    rows, notes = imp.read_workbook(str(wbpath))
    by = {(r.sheet, r.name): r for r in rows}
    assert len(rows) == 2 + 10 + 3                               # 2022 log + 2024 log + 2026 log; the Calc sheet is ignored
    r = by[("2022 PTO Log", "Daniel Jessop")]
    assert r.kind in ("Sick", "Autho. Absence") and r.absent == ""
    assert any("2026 PTO Calc" in n and "ignored" in n for n in notes)
    bad = [r for r in rows if r.problem]
    assert len(bad) == 1 and "not a date" in bad[0].problem


def test_missing_columns_are_reported(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.title = "2024 Absence Log"
    wb.active.append(["#", "Person", "Day"])
    p = tmp_path / "w.xlsx"
    wb.save(p)
    with pytest.raises(imp.ImportFailure, match="cannot find the column"):
        imp.read_workbook(str(p))


# ── matching ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,expected", [
    ("Frank Trevino", 8), ("Frank  Trevino ", 8), ("Daniel R Jessop", 26), ("Trevor Parks Jr", 2048),
    ("Emanuel H Ivy", 3755), ("Christopher Lentowski", 3754), ("Hector Hernandez", 2043), ("Sergio Hernandez", 2050),
])
def test_resolve_matches(name, expected):
    assert imp.resolve_contact(EMPLOYEES, name, imp.ALIASES) == (expected, "")


def test_resolve_alias_for_misspelled_login():
    assert imp.resolve_contact(EMPLOYEES, "Jordan Ferrel", imp.ALIASES)[0] == 3770
    assert imp.resolve_contact(EMPLOYEES, "Jordan Ferrel", {})[0] is None


@pytest.mark.parametrize("name", ["Frank Costello", "Hernandez", "Benjamin Gray", "Brian Hennessy"])
def test_resolve_never_guesses(name):
    cid, why = imp.resolve_contact(EMPLOYEES, name, imp.ALIASES)
    assert cid is None and why


def test_resolve_ambiguous_names_the_candidates():
    cid, why = imp.resolve_contact(EMPLOYEES, "Brian Hennessy")
    assert cid is None and "1788" in why and "1789" in why


def test_manual_map_wins_and_is_checked():
    assert imp.resolve_contact(EMPLOYEES, "Frank Costello", manual={"frank costello": 26}) == (26, "")
    cid, why = imp.resolve_contact(EMPLOYEES, "Frank Costello", manual={"frank costello": 99999})
    assert cid is None and "not an Employee" in why


# ── mapping ─────────────────────────────────────────────────────────────────

def src(absent="Approved", kind="PTO", hours=8, d=date(2024, 1, 2), name="Frank Trevino", notes=""):
    return imp.SourceRow("2024 Absence Log", 2, name, absent, kind, d, hours, notes)


def test_status_and_types_follow_the_workbook():
    assert imp.classify(src("Not Approved", "PTO"))[:3] == ("PTO", "", "Declined")
    assert imp.classify(src("Approved", "Autho. Absence"))[:3] == ("Autho. Absence", "Approved", "Approved")
    assert imp.classify(src("Partial Day", "", 3))[:3] == ("", "Partial Day", "Approved")
    assert imp.classify(src("Sick", ""))[:3] == ("Sick", "Approved", "Approved")
    assert imp.classify(src("", "Sick", 4))[:3] == ("Sick", "Partial Day", "Approved")          # 2022 sheet: no Abscent Type
    t, a, s, flags, prob = imp.classify(src("Approved", "Holiday"))
    assert (t, s) == ("Autho. Absence", "Approved") and any("Holiday" in f for f in flags)
    assert imp.classify(src("Approved", ""), "unpaid")[0] == "Unpaid"
    assert imp.classify(src("Approved", ""))[0] == ""


def test_unknown_values_are_refused_not_guessed():
    assert imp.classify(src("Maybe", "PTO"))[4]
    assert imp.classify(src("Approved", "Jury duty"))[4]


# ── the plan ────────────────────────────────────────────────────────────────

def plan_for(wbpath, existing=(), **kw):
    rows, _ = imp.read_workbook(str(wbpath))
    return imp.plan_import(rows, EMPLOYEES, LOOKUPS, list(existing), date(2026, 1, 1), imp.ALIASES, first_request_id=100, **kw)


def count(plan):
    return imp.summarize(plan)


def test_plan_counts_on_a_clean_database(wbpath):
    s = count(plan_for(wbpath))
    assert s[imp.INSERT] == 11              # 2022 x2; 2024: Frank x3, Hector sick/holiday/PTO, Parks; Ivy 12/31/2025; Ferrel 2025
    assert s[imp.WB_DUP] == 1 and s[imp.UNMATCHED] == 1 and s[imp.BAD] == 1 and s[imp.NOT_PAST] == 1


def test_present_rows_are_skipped_and_conflicts_reported(wbpath):
    existing = [
        {"employee_id": 3755, "day": date(2025, 12, 31), "type_id": 3, "hours": 3.0, "modified_by": ""},        # Ivy: the upgrade loaded it
        {"employee_id": 8, "day": date(2024, 3, 4), "type_id": 2, "hours": 8.0, "modified_by": ""},            # Frank: same day, Sick not PTO
    ]
    plan = plan_for(wbpath, existing)
    by = {(p.src.name, p.src.day): p for p in plan}
    assert by[("Emanuel H Ivy", date(2025, 12, 31))].action == imp.PRESENT
    assert by[("Frank Trevino", date(2024, 3, 4))].action == imp.CONFLICT
    forced = plan_for(wbpath, existing, include_conflicts=True)
    assert {(p.src.name, p.src.day): p for p in forced}[("Frank Trevino", date(2024, 3, 4))].action == imp.INSERT


def test_only_past_days_and_hours_over_eight_are_flagged(wbpath):
    plan = plan_for(wbpath)
    assert [p for p in plan if p.src.day == date(2026, 2, 2)][0].action == imp.NOT_PAST
    rows = [src(hours=22, d=date(2025, 4, 25))]
    p = imp.plan_import(rows, EMPLOYEES, LOOKUPS, [], date(2026, 1, 1), first_request_id=None)[0]
    assert p.action == imp.INSERT and any("please check" in f for f in p.flags) and p.request_id is None


def test_request_ids_are_oldest_first_after_the_highest_existing(wbpath):
    ins = sorted((p for p in plan_for(wbpath) if p.action == imp.INSERT), key=lambda p: p.request_id)
    assert [p.request_id for p in ins] == list(range(100, 100 + len(ins)))
    days = [p.src.day for p in ins]
    assert days == sorted(days)


# ── the run: dry run, apply, idempotence ────────────────────────────────────

def test_dry_run_writes_nothing_but_the_preview(tmp_path, wbpath):
    be = FakeBackend()
    db = tmp_path / "scratch.accdb"
    db.write_bytes(b"x")
    assert run(tmp_path, wbpath, be, db=db) == 0
    assert be.insert_calls == 0 and be.rows == [] and be.writable is False
    assert not list(tmp_path.glob("*.backup-*"))
    md = (tmp_path / "prev.md").read_text(encoding="utf-8")
    assert "DRY RUN" in md and "Frank Trevino" in md and "Frank Costello" in md and "would be inserted" in md
    with (tmp_path / "prev.csv").open(encoding="utf-8", newline="") as f:
        outcomes = [r["outcome"] for r in csv.DictReader(f)]
    assert outcomes.count("insert") == 11 and "unmatched name" in outcomes


def test_apply_inserts_marks_and_is_idempotent(tmp_path, wbpath):
    db = tmp_path / "scratch.accdb"
    db.write_bytes(b"ACCDB")
    be = FakeBackend(existing=[{"employee_id": 3755, "day": date(2025, 12, 31), "type_id": 3, "hours": 3.0, "request_id": 7, "modified_by": ""}])
    assert run(tmp_path, wbpath, be, "--apply", db=db) == 0
    assert be.writable is True
    assert len(be.rows) == 1 + 10
    new = [r for r in be.rows if r["modified_by"] == imp.MARKER]
    assert len(new) == 10
    assert min(r["request_id"] for r in new) == 8                      # after the highest existing Request_ID
    assert {r["created_by"] for r in new} >= {"Frank Trevino", "Daniel Jessop"}      # the worker's name, so the History list names them
    declined = [r for r in new if r["status_id"] == 3]
    assert len(declined) == 1 and declined[0]["absence_id"] is None
    assert len(list(tmp_path.glob("scratch.backup-20261107-120000.accdb"))) == 1      # the backup is next to the database
    again = run(tmp_path, wbpath, be, "--apply", db=db, now=datetime(2026, 11, 7, 12, 5, 0))
    assert again == 0 and len(be.rows) == 1 + 10 and be.insert_calls == 1               # nothing new the second time


def test_no_backup_flag_skips_the_copy(tmp_path, wbpath):
    db = tmp_path / "scratch.accdb"
    db.write_bytes(b"ACCDB")
    assert run(tmp_path, wbpath, FakeBackend(), "--apply", "--no-backup", db=db) == 0
    assert not list(tmp_path.glob("*.backup-*"))


def test_no_request_ids_flag(tmp_path, wbpath):
    be = FakeBackend()
    db = tmp_path / "scratch.accdb"
    db.write_bytes(b"x")
    assert run(tmp_path, wbpath, be, "--apply", "--no-request-ids", db=db) == 0
    assert all(r["request_id"] is None for r in be.rows)


def test_a_failed_write_propagates_and_leaves_nothing(tmp_path, wbpath, capsys):
    be = FakeBackend(fail_insert=True)
    db = tmp_path / "scratch.accdb"
    db.write_bytes(b"x")
    with pytest.raises(RuntimeError, match="disk full"):
        run(tmp_path, wbpath, be, "--apply", db=db)
    assert be.rows == []


def test_row_count_verification_after_the_write(tmp_path, wbpath, capsys):
    be = FakeBackend(lie_about_count=True)
    db = tmp_path / "scratch.accdb"
    db.write_bytes(b"x")
    assert run(tmp_path, wbpath, be, "--apply", "--no-backup", db=db) == 2
    assert "row count check failed" in capsys.readouterr().out


# ── safety guards ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["Z:\\Database\\DBMS_be.accdb", "z:/Database/DBMS_be.accdb", "\\\\server\\share\\DBMS_be.accdb"])
def test_writing_to_z_or_a_share_is_refused(tmp_path, wbpath, path, capsys):
    be = FakeBackend()
    assert run(tmp_path, wbpath, be, "--apply", db=path) == 2
    assert be.insert_calls == 0 and be.writable is None            # never even opened
    assert "--allow-live" in capsys.readouterr().out


def test_the_configured_live_path_is_refused(tmp_path, wbpath, capsys):
    db = tmp_path / "live.accdb"
    db.write_bytes(b"x")
    be = FakeBackend()
    assert run(tmp_path, wbpath, be, "--apply", db=db, live=[str(db).upper()]) == 2
    assert be.writable is None and not list(tmp_path.glob("*.backup-*"))
    assert "configured" in capsys.readouterr().out


def test_allow_live_lets_the_write_through_and_backs_up_first(tmp_path, wbpath):
    db = tmp_path / "live.accdb"
    db.write_bytes(b"x")
    be = FakeBackend()
    assert run(tmp_path, wbpath, be, "--apply", "--allow-live", db=db, live=[str(db)]) == 0
    assert be.insert_calls == 1 and len(list(tmp_path.glob("live.backup-*"))) == 1


def test_a_dry_run_on_the_live_path_is_allowed_because_it_only_reads(tmp_path, wbpath):
    be = FakeBackend()
    assert run(tmp_path, wbpath, be, db="Z:\\Database\\DBMS_be.accdb") == 0
    assert be.writable is False and be.insert_calls == 0


def test_a_database_without_the_expected_columns_gets_a_clear_message(tmp_path, wbpath, capsys):
    be = FakeBackend(problems=["T_Timeoff_logs is missing column(s): ApprovalStatus_ID, Request_ID (run the database upgrade first)"])
    assert run(tmp_path, wbpath, be, "--apply", "--no-backup") == 2
    out = capsys.readouterr().out
    assert "not ready for the import" in out and "ApprovalStatus_ID, Request_ID" in out and be.insert_calls == 0


def test_cutoff_can_be_moved(tmp_path, wbpath):
    be = FakeBackend()
    assert run(tmp_path, wbpath, be, "--apply", "--no-backup", "--before", "2024-01-01") == 0
    assert {r["day"].year for r in be.rows} == {2022}


def test_map_flag_brings_in_an_unmatched_name(tmp_path, wbpath):
    be = FakeBackend()
    assert run(tmp_path, wbpath, be, "--apply", "--no-backup", "--map", "Frank Costello=26") == 0
    assert any(r["employee_id"] == 26 and r["day"] == date(2024, 9, 3) for r in be.rows)


# ── undo ────────────────────────────────────────────────────────────────────

def test_undo_removes_only_marked_rows(tmp_path, wbpath):
    keep = {"employee_id": 8, "day": date(2026, 3, 1), "type_id": 1, "hours": 8.0, "request_id": 1, "modified_by": "Sunil"}
    be = FakeBackend(existing=[keep])
    assert run(tmp_path, wbpath, be, "--apply", "--no-backup") == 0
    n = len(be.rows)
    undo_args = ["--access-db", str(tmp_path / "scratch.accdb")]
    assert imp.run([*undo_args, "--undo"], backend_factory=lambda p, w: be, today=TODAY, now=NOW, configured_live=[]) == 0
    assert len(be.rows) == n                                         # dry run deleted nothing
    assert imp.run([*undo_args, "--undo", "--apply", "--no-backup"], backend_factory=lambda p, w: be, today=TODAY, now=NOW, configured_live=[]) == 0
    assert be.rows == [keep]


def test_skip_not_approved_leaves_declined_rows_out(tmp_path, wbpath):
    be = FakeBackend()
    assert run(tmp_path, wbpath, be, "--apply", "--no-backup", "--skip-not-approved") == 0
    assert len(be.rows) == 10 and all(r["status_id"] == 2 for r in be.rows)
