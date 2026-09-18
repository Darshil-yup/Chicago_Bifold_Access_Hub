from pathlib import Path
from hub_update.paths import InstallLayout
from hub_update.snapshot import Snapshot

def _layout(tmp_path):
    root = tmp_path / "pf"; data = tmp_path / "pd"
    (root).mkdir(); (data).mkdir()
    return InstallLayout(root, data)

def test_create_then_restore_recovers_files(tmp_path):
    lay = _layout(tmp_path)
    lay.webroot.mkdir(); (lay.webroot / "a.html").write_text("orig", encoding="utf-8")
    lay.version_file.write_text("1.0.0\n", encoding="utf-8")
    snap = Snapshot.create(lay, "1.0.0", [lay.webroot])
    # mutate the live install
    (lay.webroot / "a.html").write_text("changed", encoding="utf-8")
    (lay.webroot / "b.html").write_text("new", encoding="utf-8")
    snap.restore()
    assert (lay.webroot / "a.html").read_text(encoding="utf-8") == "orig"
    assert not (lay.webroot / "b.html").exists()  # restore replaces the tree

def test_restore_recovers_single_file(tmp_path):
    lay = _layout(tmp_path)
    lay.exe_path.write_bytes(b"OLD")
    lay.version_file.write_text("1.0.0\n", encoding="utf-8")
    snap = Snapshot.create(lay, "1.0.0", [lay.exe_path])
    lay.exe_path.write_bytes(b"NEW")
    snap.restore()
    assert lay.exe_path.read_bytes() == b"OLD"
