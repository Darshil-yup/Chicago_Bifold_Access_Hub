"""The release board follows Access, and "Show all projects" includes the project rows that belong to no inquiry."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import board_sync
from Timesheet import db as tdb, reports

PM = [(1, 0, 0, None), (2, 5, 10, 7), (3, 0, 10, None), (4, 0, 10, 7), (5, 0, None, None), (6, 3, 11, None)]
INQ = [(10, "Alpha Tower", 100), (11, "Beta Lobby", 101)]
ST = [(7, "Released for Fabrication")]
CU = [(100, "Acme Glass"), (101, "Beta Co")]
JL = [(2, "Acme Glass", "Alpha Tower", "Released for Fabrication", "<div>9</div>"), (9, "D&M", "Administrative", "Released", None)]


def test_one_row_per_inquiry_and_the_no_inquiry_rows_are_kept():
    rows = {r["job_name"]: r for r in board_sync.build_rows(PM, INQ, ST, CU, JL)}
    assert set(rows) == {"Alpha Tower", "Beta Lobby", "Administrative", "(No inquiry) project #1", "(No inquiry) project #5"}
    assert rows["Alpha Tower"]["priority"] == 2 and rows["Alpha Tower"]["panel_count"] == 9 and rows["Alpha Tower"]["customer"] == "Acme Glass"
    assert rows["Beta Lobby"]["customer"] == "Beta Co" and rows["(No inquiry) project #1"]["customer"] == "(no customer)"


def test_the_board_lists_everything_but_active_only_keeps_the_job_list(tmp_path, monkeypatch):
    monkeypatch.setattr(tdb, "DB_PATH", tmp_path / "t.db", raising=False)
    tdb.init_db()
    c = tdb.get_connection()
    assert board_sync.apply_board(board_sync.build_rows(PM, INQ, ST, CU, JL), c)["rows"] == 5
    names = [r["job_name"] for r in reports.project_status(conn=c)]
    assert names[0] == "Alpha Tower" and "(No inquiry) project #1" in names           # priority first, unprioritised last, nothing hidden
    assert board_sync.apply_board([], c)["rows"] == 0 and len(reports.project_status(conn=c)) == 5   # empty answer changes nothing
    c.close()
