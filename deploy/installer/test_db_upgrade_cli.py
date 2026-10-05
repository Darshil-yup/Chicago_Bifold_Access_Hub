"""Hermetic tests for the customer-facing database-upgrade wrapper."""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "database-changes"))

import db_upgrade_cli as cli  # noqa: E402


@pytest.fixture
def calls(monkeypatch):
    """Record sc.exe calls and upgrade_database.main calls; service state is scriptable."""
    rec = {"sc": [], "up": [], "state": ["RUNNING"], "up_rc": 0}

    def fake_sc(*args):
        rec["sc"].append(args)
        if args[0] == "stop":
            rec["state"][0] = "STOPPED"
        if args[0] == "start":
            rec["state"][0] = "RUNNING"

    monkeypatch.setattr(cli, "_sc", fake_sc)
    monkeypatch.setattr(cli, "_service_state", lambda: rec["state"][0])
    monkeypatch.setattr(cli, "_wait_state", lambda want, s: rec["state"][0] == want)

    def fake_up_main(argv):
        rec["up"].append(list(argv))
        return rec["up_rc"]

    monkeypatch.setattr(cli.up, "main", fake_up_main)
    monkeypatch.setenv("HUB_DATA_DIR", "unused")
    return rec


def test_hub_env_default_database_is_found_and_bom_tolerated(tmp_path, monkeypatch):
    (tmp_path / "hub.env").write_bytes(b'\xef\xbb\xbfFOO=1\nACCESS_DB_PATH="C:\\Database\\DBMS_be.accdb"\n')
    monkeypatch.setenv("HUB_DATA_DIR", str(tmp_path))
    assert cli._db_from_hub_env() == r"C:\Database\DBMS_be.accdb"


def test_no_hub_env_means_no_default(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_DATA_DIR", str(tmp_path))
    assert cli._db_from_hub_env() == ""


def test_preview_never_touches_the_service(calls):
    rc = cli.main(["--db", "x.accdb"])
    assert rc == 0
    assert calls["sc"] == []
    assert calls["up"][0][:2] == ["--db", "x.accdb"] and "--apply" not in calls["up"][0]


def test_preview_passes_the_exit_code_through(calls):
    calls["up_rc"] = 3  # "changes pending"
    assert cli.main(["--db", "x.accdb"]) == 3


def test_apply_stops_then_restarts_a_running_hub(calls):
    rc = cli.main(["--db", "x.accdb", "--apply", "--yes", "--timesheet-db", "t.db"])
    assert rc == 0
    assert [c[0] for c in calls["sc"] if c[0] in ("stop", "start")] == ["stop", "start"]
    argv = calls["up"][0]
    assert "--apply" in argv and "--yes" in argv
    assert argv[argv.index("--timesheet-db") + 1] == "t.db"


def test_hub_is_restarted_even_when_the_upgrade_fails_and_rolls_back(calls):
    calls["up_rc"] = 1
    assert cli.main(["--db", "x.accdb", "--apply", "--yes"]) == 1
    assert [c[0] for c in calls["sc"] if c[0] in ("stop", "start")] == ["stop", "start"]


def test_a_stopped_hub_is_left_stopped(calls):
    calls["state"][0] = "STOPPED"
    cli.main(["--db", "x.accdb", "--apply", "--yes"])
    assert calls["sc"] == []


def test_apply_is_refused_when_the_hub_will_not_stop(calls, monkeypatch):
    monkeypatch.setattr(cli, "_wait_state", lambda want, s: False)
    assert cli.main(["--db", "x.accdb", "--apply", "--yes"]) == 2
    assert calls["up"] == []  # the database was never touched
