from pathlib import Path
from hub_update.__main__ import main
from hub_update.orchestrator import UpdateResult
import hub_update.__main__ as m

def test_main_success_returns_zero(tmp_path, monkeypatch):
    pkg = tmp_path / "u.hubpkg"; pkg.write_bytes(b"x")
    msgs = []
    monkeypatch.setattr(m, "apply_module",
        lambda *a, **k: UpdateResult(True, "1.0.0", "1.1.0", "done"))
    rc = main([str(pkg), "--install-root", str(tmp_path), "--data-root", str(tmp_path)],
              notify=lambda kind, title, msg: msgs.append((kind, msg)))
    assert rc == 0 and msgs and msgs[0][0] == "info"

def test_main_rollback_returns_nonzero(tmp_path, monkeypatch):
    pkg = tmp_path / "u.hubpkg"; pkg.write_bytes(b"x")
    monkeypatch.setattr(m, "apply_module",
        lambda *a, **k: UpdateResult(False, "1.0.0", "1.0.0", "bad", rolled_back=True))
    rc = main([str(pkg), "--install-root", str(tmp_path), "--data-root", str(tmp_path)],
              notify=lambda *a: None)
    assert rc != 0
