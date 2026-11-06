"""Merge-Databases on the timesheet scenario: a pilot copy that grew separately from the main database."""
import sqlite3
from pathlib import Path

import pytest

import merge_databases as md

SCHEMA = """
    CREATE TABLE T_Contacts (ID INTEGER PRIMARY KEY, Company TEXT);
    CREATE TABLE T_TimeSheetServiceItems (ID INTEGER PRIMARY KEY, ServiceItem TEXT);
    CREATE TABLE T_TimeSheetList (ID INTEGER PRIMARY KEY, EmpID_YY_WK TEXT, Employee_ID INTEGER, Wk_St_Date TEXT, Notes TEXT);
    CREATE TABLE T_TimeSheetDetails (ID INTEGER PRIMARY KEY, EmpID_YY_WK TEXT, Employee_ID INTEGER, Project_ID INTEGER,
                                     ServiceItem_ID INTEGER, Time_Monday REAL);
    CREATE TABLE T_TimeSheetClocking (ID INTEGER PRIMARY KEY, Employee_ID INTEGER, Dt_Date TEXT, Clock_In TEXT, Clock_Out TEXT, Duration REAL);
    CREATE TABLE T_Email_Outbox (ID INTEGER PRIMARY KEY, Subject TEXT, Status TEXT);
    CREATE TABLE T_Hub_Settings (ID INTEGER PRIMARY KEY, SettingName TEXT, SettingValue TEXT);
"""


def ts_db(path, contacts=((1, "Ann"), (2, "Bob"), (500, "Job One")), items=((1, "Cutting"),), weeks=(), lines=(), clocks=(), outbox=(), settings=()):
    c = sqlite3.connect(path)
    c.executescript(SCHEMA)
    c.executemany("INSERT INTO T_Contacts VALUES (?,?)", contacts)
    c.executemany("INSERT INTO T_TimeSheetServiceItems VALUES (?,?)", items)
    c.executemany("INSERT INTO T_TimeSheetList VALUES (?,?,?,?,?)", weeks)
    c.executemany("INSERT INTO T_TimeSheetDetails VALUES (?,?,?,?,?,?)", lines)
    c.executemany("INSERT INTO T_TimeSheetClocking VALUES (?,?,?,?,?,?)", clocks)
    c.executemany("INSERT INTO T_Email_Outbox VALUES (?,?,?)", outbox)
    c.executemany("INSERT INTO T_Hub_Settings VALUES (?,?,?)", settings)
    c.commit()
    c.close()


@pytest.fixture()
def folder(tmp_path):
    for d in ("incoming", "destination"):
        (tmp_path / d).mkdir()
    return tmp_path


def pair(folder, main: dict, test: dict):
    main_p, test_p = folder / "destination" / "main.db", folder / "incoming" / "pilot.db"
    ts_db(main_p, **main)
    ts_db(test_p, **test)
    return main_p


def run(folder, apply=False, **kw):
    out = []
    code = md.run(folder, apply, True, None, None, out=out.append, **kw)
    return code, "\n".join(out)


def rows(path, sql):
    c = sqlite3.connect(path)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


def test_a_pilot_week_with_a_clashing_id_is_copied_with_its_lines_under_a_fresh_id(folder):
    main = pair(folder,
                dict(weeks=[(111, "1_26_40", 1, "2026-09-27", None)], lines=[(1, "1_26_40", 1, 500, 1, 8)]),
                dict(weeks=[(111, "2_26_43", 2, "2026-10-18", None)], lines=[(9, "2_26_43", 2, 500, 1, 7), (10, "2_26_43", 2, 500, 1, 6)]))
    code, text = run(folder, apply=True)
    assert code == 0
    assert rows(main, "SELECT EmpID_YY_WK FROM T_TimeSheetList ORDER BY EmpID_YY_WK") == [("1_26_40",), ("2_26_43",)]
    assert rows(main, "SELECT ID FROM T_TimeSheetList WHERE EmpID_YY_WK = '1_26_40'") == [(111,)]          # the main database's own week is untouched
    assert rows(main, "SELECT Time_Monday FROM T_TimeSheetDetails WHERE EmpID_YY_WK = '2_26_43' ORDER BY Time_Monday") == [(6.0,), (7.0,)]
    assert rows(main, "SELECT COUNT(*) FROM T_TimeSheetDetails")[0][0] == 3


def test_a_week_the_main_database_already_has_is_never_merged(folder):
    main = pair(folder,
                dict(weeks=[(1, "1_26_40", 1, "2026-09-27", None)], lines=[(1, "1_26_40", 1, 500, 1, 8)]),
                dict(weeks=[(1, "1_26_40", 1, "2026-09-27", None)], lines=[(1, "1_26_40", 1, 500, 1, 8), (2, "1_26_40", 1, 500, 1, 3)]))
    code, text = run(folder, apply=True)
    assert rows(main, "SELECT COUNT(*) FROM T_TimeSheetDetails")[0][0] == 1                                  # the extra pilot line is not added
    assert "different lines" in text


def test_the_same_week_with_the_same_lines_is_already_there(folder):
    main = pair(folder, dict(weeks=[(1, "1_26_40", 1, "2026-09-27", None)], lines=[(1, "1_26_40", 1, 500, 1, 8)]),
                dict(weeks=[(5, "1_26_40", 1, "2026-09-27", None)], lines=[(7, "1_26_40", 1, 500, 1, 8)]))
    code, text = run(folder, apply=True)
    assert code == 0 and "nothing to copy" in text.lower()
    assert rows(main, "SELECT COUNT(*) FROM T_TimeSheetList")[0][0] == 1


def test_a_line_that_points_at_a_job_the_main_database_lacks_is_not_copied(folder):
    main = pair(folder, dict(),
                dict(weeks=[(3, "2_26_43", 2, "2026-10-18", None)],
                     lines=[(1, "2_26_43", 2, 500, 1, 7), (2, "2_26_43", 2, 777, 1, 5)]))        # job 777 is in neither database
    code, text = run(folder, apply=True)
    assert rows(main, "SELECT COUNT(*) FROM T_TimeSheetDetails")[0][0] == 1
    assert "Project_ID 777 is not in T_Contacts" in text


def test_a_line_with_no_week_anywhere_is_not_copied(folder):
    main = pair(folder, dict(), dict(lines=[(1, "9_26_43", 2, 500, 1, 7)]))
    code, text = run(folder, apply=True)
    assert rows(main, "SELECT COUNT(*) FROM T_TimeSheetDetails")[0][0] == 0 and "has no header" in text


def test_clock_punches_are_matched_by_person_and_day_not_by_id(folder):
    main = pair(folder,
                dict(clocks=[(14, 1, "2026-10-12", "2026-10-12 07:00:00", "2026-10-12 15:30:00", 8.0)]),
                dict(clocks=[(14, 2, "2026-10-13", "2026-10-13 07:00:00", "2026-10-13 15:30:00", 8.0),          # same ID, another person and day
                             (15, 1, "2026-10-12", "2026-10-12 07:00:00", "2026-10-12 15:30:00", 8.0),          # the same punch under another ID
                             (16, 1, "2026-10-14", "2026-10-14 07:00:00", "2026-10-14 16:00:00", 8.5),
                             (17, 1, "2026-10-12", "2026-10-12 08:00:00", "2026-10-12 12:00:00", 3.5)]))         # same person and day, other times
    code, text = run(folder, apply=True)
    got = rows(main, "SELECT Employee_ID, Dt_Date FROM T_TimeSheetClocking ORDER BY Dt_Date, Employee_ID")
    assert got == [(1, "2026-10-12"), (2, "2026-10-13"), (1, "2026-10-14")]
    assert "with different values" in text and "Employee_ID, Dt_Date = 1, 2026-10-12" in text


def test_hub_settings_and_the_outbox_are_left_alone_unless_asked(folder):
    main = pair(folder, dict(), dict(outbox=[(1, "TEST email to a customer", "pending")], settings=[(1, "enabled", "1")]))
    code, text = run(folder, apply=True)
    assert rows(main, "SELECT COUNT(*) FROM T_Email_Outbox")[0][0] == 0 and rows(main, "SELECT COUNT(*) FROM T_Hub_Settings")[0][0] == 0
    assert "Left alone on purpose" in text and "T_Email_Outbox" in text
    run(folder, apply=True, include_config=True)
    assert rows(main, "SELECT COUNT(*) FROM T_Email_Outbox")[0][0] == 1


def test_a_row_the_main_database_refuses_is_skipped_and_the_rest_of_the_table_still_goes_in(folder):
    main = folder / "destination" / "main.db"
    c = sqlite3.connect(main)
    c.executescript("CREATE TABLE T_Parts (ID INTEGER PRIMARY KEY, PartNo TEXT UNIQUE, Name TEXT);")
    c.execute("INSERT INTO T_Parts VALUES (1, 'A-1', 'main A')")
    c.commit(); c.close()
    c = sqlite3.connect(folder / "incoming" / "pilot.db")
    c.executescript("CREATE TABLE T_Parts (ID INTEGER PRIMARY KEY, PartNo TEXT, Name TEXT);")
    c.executemany("INSERT INTO T_Parts VALUES (?,?,?)", [(2, "A-1", "pilot A"), (3, "B-2", "pilot B")])
    c.commit(); c.close()
    code, text = run(folder, apply=True, all_tables=True)
    assert rows(main, "SELECT PartNo FROM T_Parts ORDER BY ID") == [("A-1",), ("B-2",)] and "already has a row like it" in text and code == 0


def test_hub_working_files_are_recognised_not_merged(folder):
    ts_db(folder / "destination" / "main.db")
    w = sqlite3.connect(folder / "incoming" / "timesheet.db")
    w.executescript("CREATE TABLE entries (id TEXT); CREATE TABLE clock_events (id INTEGER);")
    w.commit(); w.close()
    code, text = run(folder)
    assert "Hub working file" in text and "not in the main database" not in text


def test_the_check_finds_orphans_duplicates_and_missing_references(folder):
    main = folder / "destination" / "main.db"
    ts_db(main, weeks=[(1, "1_26_40", 1, "2026-09-27", None), (2, "1_26_40", 1, "2026-09-27", None)],
          lines=[(1, "9_9_9", 1, 500, 1, 8), (2, "1_26_40", 1, 888, 1, 8)],
          clocks=[(1, 1, "2026-10-12", "a", "b", 1.0), (2, 1, "2026-10-12", "a", "b", 1.0)])
    dest = md.open_db(str(main), readonly=True)
    found = {t: n for t, n, _ in md.check_integrity(dest)}
    dest.close()
    assert found["timesheet weeks that appear more than once"] == 1
    assert found["timesheet lines whose week has no header (orphans)"] == 1
    assert any("more than one punch" in t for t in found)
    assert any("project_id points at a contact" in t for t in found)


def test_after_a_copy_the_check_reports_nothing_new(folder):
    pair(folder, dict(weeks=[(1, "1_26_40", 1, "2026-09-27", None)], lines=[(1, "1_26_40", 1, 500, 1, 8)]),
         dict(weeks=[(5, "2_26_43", 2, "2026-10-18", None)], lines=[(7, "2_26_43", 2, 500, 1, 6)]))
    code, text = run(folder, apply=True)
    assert code == 0 and "found nothing new wrong" in text


def test_check_mode_writes_a_report(folder):
    ts_db(folder / "destination" / "main.db")
    assert md.run_check(folder, out=lambda *_: None) == 0 and list((folder / "reports").glob("main-check-*.txt"))


def test_a_person_or_job_added_in_the_pilot_comes_over_first_so_its_hours_can_follow(folder):
    main = pair(folder, dict(),
                dict(contacts=[(1, "Ann"), (2, "Bob"), (500, "Job One"), (777, "Pilot-only job")],
                     weeks=[(3, "2_26_43", 2, "2026-10-18", None)], lines=[(2, "2_26_43", 2, 777, 1, 5)]))
    run(folder, apply=True)
    assert rows(main, "SELECT Company FROM T_Contacts WHERE ID = 777") == [("Pilot-only job",)]
    assert rows(main, "SELECT COUNT(*) FROM T_TimeSheetDetails")[0][0] == 1


def test_the_shops_other_tables_are_outside_the_default_scope(folder):
    main = pair(folder, dict(), dict(weeks=[(3, "2_26_43", 2, "2026-10-18", None)]))
    for db in (main, folder / "incoming" / "pilot.db"):
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE T_InventoryLog (ID INTEGER PRIMARY KEY, Part_ID INTEGER, Quantity REAL)")
        if db != main:
            c.execute("INSERT INTO T_InventoryLog VALUES (1, 5, 10)")
        c.commit(); c.close()
    code, text = run(folder, apply=True)
    assert rows(main, "SELECT COUNT(*) FROM T_InventoryLog")[0][0] == 0 and "Outside the default scope" in text and "T_InventoryLog" in text
    assert rows(main, "SELECT COUNT(*) FROM T_TimeSheetList")[0][0] == 1                                       # the timesheet week did go in
    run(folder, apply=True, all_tables=True)
    assert rows(main, "SELECT COUNT(*) FROM T_InventoryLog")[0][0] == 1


def test_a_week_header_the_main_database_refuses_takes_its_lines_with_it_so_nothing_is_orphaned(folder):
    main = pair(folder, dict(weeks=[(1, "2_26_43", 2, "2026-10-18", None)]),
                dict(weeks=[(5, "2_26_43_B", 2, "2026-10-18", None)], lines=[(7, "2_26_43_B", 2, 500, 1, 6)]))
    c = sqlite3.connect(main)
    c.execute("CREATE UNIQUE INDEX one_week ON T_TimeSheetList (Employee_ID, Wk_St_Date)")        # the main database allows one header a person a week
    c.commit(); c.close()
    code, text = run(folder, apply=True)
    assert rows(main, "SELECT COUNT(*) FROM T_TimeSheetList")[0][0] == 1
    assert rows(main, "SELECT COUNT(*) FROM T_TimeSheetDetails")[0][0] == 0, "lines must not be copied without their week"
    assert "found nothing new wrong" in text


def test_a_lost_attachment_column_is_not_compared_so_a_second_run_finds_no_phantom_conflicts(folder):
    main = folder / "destination" / "main.db"
    for db, val in ((main, None), (folder / "incoming" / "pilot.db", "a picture")):
        c = sqlite3.connect(db)
        c.executescript("CREATE TABLE T_Contacts (ID INTEGER PRIMARY KEY, Company TEXT, ProfilePicture TEXT);")
        c.execute("INSERT INTO T_Contacts VALUES (1, 'Acme', ?)", (val,))
        c.commit(); c.close()
    code, text = run(folder)
    assert "conflicts" in text and rows(main, "SELECT COUNT(*) FROM T_Contacts")[0][0] == 1
    assert "with different values" not in text                      # the picture is not compared, so the row is simply already there
