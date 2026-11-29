"""Merge-Databases: rows missing from the main database are copied, identical rows are left, clashes are reported and never overwritten."""
import sqlite3
from pathlib import Path

import pytest

import merge_databases as md


def make(path: Path, rows: dict):
    """A small database: T_Contacts (keyed), T_Notes (no key) and a table the other side lacks."""
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE T_Contacts (ID INTEGER PRIMARY KEY, Company TEXT, Phone TEXT, Joined TEXT, Active INTEGER);
        CREATE TABLE T_Notes (Note TEXT, Day TEXT);
        CREATE TABLE T_Only_Here (ID INTEGER PRIMARY KEY, X TEXT);
    """)
    for r in rows.get("contacts", []):
        c.execute("INSERT INTO T_Contacts VALUES (?,?,?,?,?)", r)
    for r in rows.get("notes", []):
        c.execute("INSERT INTO T_Notes VALUES (?,?)", r)
    for r in rows.get("only", []):
        c.execute("INSERT INTO T_Only_Here VALUES (?,?)", r)
    c.commit(); c.close()


def count(path, table):
    c = sqlite3.connect(path)
    try:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        c.close()


@pytest.fixture()
def folder(tmp_path):
    for d in ("incoming", "destination"):
        (tmp_path / d).mkdir()
    return tmp_path


def setup(folder, main_rows, test_rows, extra=None):
    main = folder / "destination" / "main.db"
    make(main, main_rows)
    test = folder / "incoming" / "test.db"
    make(test, test_rows)
    return main, test


def run(folder, **kw):
    out = []
    code = md.run(folder, kw.pop("apply", False), kw.pop("yes", True), kw.pop("only", None), kw.pop("skip", None), out=out.append, ask=lambda *_: "YES", all_tables=True)
    return code, "\n".join(out)


def test_a_preview_changes_nothing_and_says_what_would_be_copied(folder):
    main, _ = setup(folder, {"contacts": [(1, "Acme", "555", "2026-01-02 08:00:00", 1)]},
                    {"contacts": [(1, "Acme", "555", "2026-01-02 08:00:00", 1), (2, "Bravo", "556", "2026-02-02", 1), (3, "Cyan", "557", None, 0)]})
    code, text = run(folder)
    assert code == 0 and count(main, "T_Contacts") == 1
    line = [ln for ln in text.splitlines() if ln.strip().startswith("T_Contacts")][0].split()
    assert line[1:5] == ["3", "2", "1", "0"]                    # read 3, would copy 2, already there 1, conflicts 0
    assert "PREVIEW" in text


def test_apply_copies_only_the_missing_rows_and_keeps_their_keys(folder):
    main, _ = setup(folder, {"contacts": [(1, "Acme", "555", "2026-01-02 08:00:00", 1)]},
                    {"contacts": [(1, "Acme", "555", "2026-01-02 08:00:00", 1), (7, "Bravo", "556", "2026-02-02", 1)]})
    code, text = run(folder, apply=True)
    assert code == 0 and count(main, "T_Contacts") == 2
    c = sqlite3.connect(main)
    assert c.execute("SELECT Company FROM T_Contacts WHERE ID = 7").fetchone()[0] == "Bravo"
    c.close()
    assert list((folder / "reports").glob("merge-report-*.txt")) and list((folder / "destination").glob("main.merge-backup-*.db"))


def test_running_it_twice_copies_nothing_the_second_time(folder):
    main, _ = setup(folder, {}, {"contacts": [(1, "A", "1", None, 1), (2, "B", "2", None, 1)], "notes": [("n1", "2026-01-01"), ("n2", "2026-01-02")]})
    run(folder, apply=True)
    code, text = run(folder, apply=True)
    assert code == 0 and "nothing to copy" in text.lower()
    assert count(main, "T_Contacts") == 2 and count(main, "T_Notes") == 2


def test_the_same_key_with_different_values_is_a_conflict_and_is_not_overwritten(folder):
    main, _ = setup(folder, {"contacts": [(5, "Real Co", "111", None, 1)]}, {"contacts": [(5, "Test Co", "999", None, 1)]})
    code, text = run(folder, apply=True)
    c = sqlite3.connect(main)
    assert c.execute("SELECT Company FROM T_Contacts WHERE ID = 5").fetchone()[0] == "Real Co"
    c.close()
    assert "conflict" in text and count(main, "T_Contacts") == 1


def test_a_table_with_no_key_is_matched_by_its_values(folder):
    main, _ = setup(folder, {"notes": [("keep", "2026-01-01")]}, {"notes": [("keep", "2026-01-01"), ("new", "2026-01-02")]})
    run(folder, apply=True)
    assert count(main, "T_Notes") == 2


def test_dates_written_differently_count_as_the_same_row(folder):
    main, _ = setup(folder, {"contacts": [(1, "A", "1", "2026-01-02 08:00:00", 1)]}, {"contacts": [(1, "A", "1", "2026-01-02T08:00:00", 1)]})
    code, text = run(folder)
    assert "conflict" not in text.lower().replace("conflicts", "")


def test_a_table_the_main_database_lacks_is_reported_not_copied(folder):
    main = folder / "destination" / "main.db"
    c = sqlite3.connect(main); c.execute("CREATE TABLE T_Contacts (ID INTEGER PRIMARY KEY, Company TEXT)"); c.commit(); c.close()
    test = folder / "incoming" / "test.db"
    make(test, {"contacts": [(1, "A", "1", None, 1)], "only": [(1, "x")]})
    code, text = run(folder, apply=True)
    assert code == 0 and "T_Only_Here" in text and "not in the main database" in text and count(main, "T_Contacts") == 1


def test_only_and_skip_limit_the_tables(folder):
    main, _ = setup(folder, {}, {"contacts": [(1, "A", "1", None, 1)], "notes": [("n", "d")]})
    run(folder, apply=True, only={"t_notes"})
    assert count(main, "T_Contacts") == 0 and count(main, "T_Notes") == 1
    run(folder, apply=True, skip={"t_notes"})
    assert count(main, "T_Contacts") == 1


def test_the_main_database_can_be_named_in_a_text_note(folder, tmp_path_factory):
    away = tmp_path_factory.mktemp("elsewhere") / "DBMS_be.db"
    make(away, {})
    (folder / "destination" / "where.txt").write_text(f'# the main database\n"{away}"\n', encoding="utf-8")
    make(folder / "incoming" / "test.db", {"contacts": [(1, "A", "1", None, 1)]})
    code, _ = run(folder, apply=True)
    assert code == 0 and count(away, "T_Contacts") == 1


def test_a_note_pointing_nowhere_is_explained(folder):
    (folder / "destination" / "where.txt").write_text("Z:\\nope\\DBMS_be.accdb\n", encoding="utf-8")
    make(folder / "incoming" / "test.db", {})
    with pytest.raises(SystemExit) as e:
        run(folder)
    assert "was not found" in str(e.value)


def test_a_file_in_incoming_that_is_the_main_database_is_ignored(folder):
    main = folder / "destination" / "main.db"
    make(main, {"contacts": [(1, "A", "1", None, 1)]})
    (folder / "destination" / "where.txt").write_text(str(main), encoding="utf-8")
    (folder / "incoming" / "main.db").write_bytes(main.read_bytes())          # a different file, same content: merged, all "already there"
    code, text = run(folder)
    assert code == 0 and "already there" in text


def test_nothing_incoming_says_so(folder):
    make(folder / "destination" / "main.db", {})
    code, text = run(folder)
    assert code == 1 and "put the database files" in text.lower()


def test_one_failing_table_does_not_stop_the_others(folder, monkeypatch):
    main, _ = setup(folder, {}, {"contacts": [(1, "A", "1", None, 1)], "notes": [("n", "d")]})
    real = md.SqliteDb.insert_one

    def flaky(self, table, cols, row):
        if table == "T_Contacts":
            raise RuntimeError("disk full")
        return real(self, table, cols, row)
    monkeypatch.setattr(md.SqliteDb, "insert_one", flaky)
    code, text = run(folder, apply=True)
    assert code == 4 and "rolled back" in text and count(main, "T_Notes") == 1 and count(main, "T_Contacts") == 0


def test_value_conversion_for_an_access_destination():
    from datetime import datetime
    assert md.to_dest_type("2026-10-25 07:30:00", "DATETIME") == datetime(2026, 10, 25, 7, 30)
    assert md.to_dest_type("2026-10-25", "DATETIME") == datetime(2026, 10, 25)
    assert md.to_dest_type(1, "BIT") is True and md.to_dest_type(0, "BIT") is False
    assert md.to_dest_type("7", "LONG") == 7 and md.to_dest_type("7.5", "DOUBLE") == 7.5
    assert md.to_dest_type(None, "LONG") is None
