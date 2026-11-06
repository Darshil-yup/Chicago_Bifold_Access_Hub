from hub_manager import merge_ctl

# Laid out exactly as format_report() in merge_databases.py prints it (checked against D:\Data Merge\reports\merge-preview-*.txt).
REPORT = r"""MAIN DATABASE: Z:\Database\DBMS_be.accdb  (147 MB, last changed 2026-10-27 22:02)
PREVIEW (nothing was changed) - 2026-10-27 22:05

From CBF Timesheet.xlsm
  table                                 read would be copied  already there  conflicts  not copied
  T_TimeSheetList                        273             220             47          5           1
      not copied: Frank is not linked to a person in Access (252 punches)
      not copied: Diana is not linked to a person in Access (22 punches)
      not copied: Sunil S. is not linked to a person in Access (1 lines)
      not copied: a week with no key (EmpID_YY_WK)
  T_EmployeeClocking                    6410            2073           4337          0           0
  T_Contacts                                  note: nothing to compare
From pending_transactions.db
  table                                 read would be copied  already there  conflicts  not copied
  pending_transactions.db             a Hub working file: it holds a copy of what is in Access (or the Hub's own history), nothing to merge

Total would be copied: 2293   already there: 4384   conflicts left for a person to decide: 5   not copied: 1   tables that failed: 0
"""


def test_parse_rows_reads_the_table_lines_and_remembers_the_source():
    rows = merge_ctl.parse_rows(REPORT)
    assert rows[0] == {"source": "CBF Timesheet.xlsm", "table": "T_TimeSheetList", "read": 273, "copied": 220, "existing": 47, "conflicts": 5, "skipped": 1}
    assert [r["table"] for r in rows] == ["T_TimeSheetList", "T_EmployeeClocking"]


def test_parse_unlinked_lists_each_name_once_with_the_total_count():
    got = merge_ctl.parse_unlinked(REPORT + "      not copied: Frank is not linked to a person in Access (10 lines)\n")
    assert {g["name"]: g["count"] for g in got} == {"Frank": 262, "Diana": 22, "Sunil S.": 1}
    assert {g["name"]: g["kind"] for g in got}["Diana"] == "punches"


def test_employee_map_is_read_and_written_without_losing_lines(tmp_path):
    inc = tmp_path / "incoming"; inc.mkdir()
    (inc / "employee-map.csv").write_text("Frank,8\n", encoding="utf-8")
    merge_ctl.set_mapping(tmp_path, "Travor", 2048)
    merge_ctl.set_mapping(tmp_path, "frank", 9)                       # same name (any case) is replaced, not repeated
    assert merge_ctl.read_map(tmp_path) == {"frank": 9, "travor": 2048}
    assert (inc / "employee-map.csv").read_text(encoding="utf-8").count("\n") == 2


def test_set_mapping_rejects_nonsense(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        merge_ctl.set_mapping(tmp_path, "", 5)
    with pytest.raises(ValueError):
        merge_ctl.set_mapping(tmp_path, "Frank", 0)


def test_run_engine_captures_the_printed_text_and_the_exit_code(tmp_path):
    def fake_run(folder, apply, yes, only, skip, out=print, **kw):
        out("hello"); out("world"); return 0
    got = merge_ctl.run_engine(fake_run, tmp_path, apply=False, yes=False, only=None, skip=None)
    assert got == {"code": 0, "text": "hello\nworld"}


def test_run_engine_turns_a_systemexit_message_into_text(tmp_path):
    def fake_run(folder, **kw):
        raise SystemExit("The tool could not find which database is the main one.")
    got = merge_ctl.run_engine(fake_run, tmp_path)
    assert got["code"] == 1 and "could not find" in got["text"]


def test_run_engine_passes_ask_only_to_functions_that_take_it(tmp_path):
    seen = {}
    def with_ask(folder, out=print, ask=input):
        seen["ask"] = ask("?"); return 0
    def without_ask(folder, out=print, main=None):
        seen["main"] = main; return 0
    assert merge_ctl.run_engine(with_ask, tmp_path)["code"] == 0 and seen["ask"] == ""
    assert merge_ctl.run_engine(without_ask, tmp_path, main="x.accdb")["code"] == 0 and seen["main"] == "x.accdb"


def test_names_with_commas_and_quotes_round_trip(tmp_path):
    merge_ctl.set_mapping(tmp_path, "Smith, John", 12)
    merge_ctl.set_mapping(tmp_path, 'Joe "JJ" Lee', 13)
    assert merge_ctl.read_map(tmp_path) == {"smith, john": 12, 'joe "jj" lee': 13}


def test_rewriting_keeps_header_comment_and_other_rows_and_their_case(tmp_path):
    inc = tmp_path / "incoming"; inc.mkdir()
    (inc / "employee-map.csv").write_text("name,contact_id\n# kept note\nFrank,8\nDiana,x\n", encoding="utf-8")
    merge_ctl.set_mapping(tmp_path, "frank", 9)
    merge_ctl.set_mapping(tmp_path, "Travor", 2048)
    lines = (inc / "employee-map.csv").read_text(encoding="utf-8").splitlines()
    assert lines == ["name,contact_id", "# kept note", "Frank,9", "Diana,x", "Travor,2048"]


def test_set_mapping_needs_a_real_contact_id(tmp_path):
    import pytest
    for bad in (None, "abc", "", -3):
        with pytest.raises(ValueError, match="Choose a contact."):
            merge_ctl.set_mapping(tmp_path, "Frank", bad)


def test_run_engine_keeps_a_non_zero_integer_systemexit_as_the_code(tmp_path):
    def fake_run(folder, **kw):
        raise SystemExit(2)
    assert merge_ctl.run_engine(fake_run, tmp_path) == {"code": 2, "text": ""}


def test_main_info_reports_a_missing_destination_folder(tmp_path, monkeypatch):
    import merge_databases as md
    def boom(*a, **k):
        raise FileNotFoundError("no destination folder")
    monkeypatch.setattr(md, "read_destination", boom)
    got = merge_ctl.main_info(tmp_path)
    assert got["ok"] is False and "no destination folder" in got["message"]
