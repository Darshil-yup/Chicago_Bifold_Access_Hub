import sqlite3
from pathlib import Path
import pytest
from hub_update.migrate import Ledger, run_migrations

def _db(tmp_path):
    p = tmp_path / "queue.db"; conn = sqlite3.connect(p)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)"); conn.commit(); conn.close()
    return {"queue": str(p)}

def test_runs_sql_in_order_and_records(tmp_path):
    md = tmp_path / "m"; md.mkdir()
    (md / "001_a.sql").write_text("INSERT INTO t (id) VALUES (1);", encoding="utf-8")
    (md / "002_b.sql").write_text("INSERT INTO t (id) VALUES (2);", encoding="utf-8")
    led = Ledger.load(tmp_path / "applied.json")
    db = _db(tmp_path)
    applied = run_migrations(md, led, db)
    assert applied == ["001_a", "002_b"]
    conn = sqlite3.connect(db["queue"])
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2

def test_skips_already_applied(tmp_path):
    md = tmp_path / "m"; md.mkdir()
    (md / "001_a.sql").write_text("INSERT INTO t (id) VALUES (1);", encoding="utf-8")
    led = Ledger.load(tmp_path / "applied.json"); led.record("001_a")
    db = _db(tmp_path)
    assert run_migrations(md, led, db) == []
    conn = sqlite3.connect(db["queue"])
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0

def test_failing_migration_raises(tmp_path):
    md = tmp_path / "m"; md.mkdir()
    (md / "001_bad.sql").write_text("THIS IS NOT SQL;", encoding="utf-8")
    led = Ledger.load(tmp_path / "applied.json")
    with pytest.raises(Exception):
        run_migrations(md, led, _db(tmp_path))
    assert "001_bad" not in Ledger.load(tmp_path / "applied.json").applied
