from pathlib import Path
from types import SimpleNamespace

import pytest

from hub_manager import db_ctl


def _layout(tmp_path, env="ACCESS_DB_PATH={db}\n", db_exists=True):
    db = tmp_path / "DBMS_be.accdb"
    if db_exists:
        db.write_bytes(b"x")
    (tmp_path / "hub.env").write_text(env.format(db=db), encoding="utf-8")
    return SimpleNamespace(data_root=tmp_path, history_log=tmp_path / "logs" / "update.log")


def _engine(monkeypatch, *answers):
    calls = []
    it = iter(answers)
    monkeypatch.setattr(db_ctl, "_engine", lambda db, rd, *flags: (calls.append(flags), next(it))[1])
    return calls


def test_nothing_pending_means_no_backup_and_no_changes(tmp_path, monkeypatch):
    calls = _engine(monkeypatch, (0, "Already up to date"))
    assert "already up to date" in db_ctl.upgrade(_layout(tmp_path))
    assert calls == [()]                                              # only the preview ran


def test_pending_changes_are_applied(tmp_path, monkeypatch):
    calls = _engine(monkeypatch, (3, "12 change(s) pending."), (0, "x\nDone. Backup kept at: Z:\\b.accdb"))
    note = db_ctl.upgrade(_layout(tmp_path))
    assert calls == [(), ("--apply", "--yes")] and "upgraded" in note and "Z:\\b.accdb" in note


@pytest.mark.parametrize("first,second,word", [((2, "STOP: Cannot open the database: x"), None, "Cannot open"),
                                              ((3, "pending"), (2, "STOP: DBMS_be.laccdb shows the database is open"), "is open"),
                                              ((3, "pending"), (1, "FAILED: boom\nRestored the database"), "boom")])
def test_a_database_that_cannot_be_upgraded_stops_the_update(tmp_path, monkeypatch, first, second, word):
    _engine(monkeypatch, *[a for a in (first, second) if a])
    with pytest.raises(RuntimeError) as e:
        db_ctl.upgrade(_layout(tmp_path))
    assert word in str(e.value) and "run the update again" in str(e.value)


def test_a_missing_path_or_file_is_reported_but_does_not_block_the_update(tmp_path, monkeypatch):
    _engine(monkeypatch)
    assert "not checked" in db_ctl.upgrade(_layout(tmp_path, env="OTHER=1\n"))
    assert "not checked" in db_ctl.upgrade(_layout(tmp_path / "n", db_exists=False)) if (tmp_path / "n").mkdir() is None else False
