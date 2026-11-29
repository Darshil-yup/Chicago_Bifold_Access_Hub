from pathlib import Path
from hub_update.paths import InstallLayout
from hub_update.manifest import Component
from hub_update import apply

def _pkg(tmp_path):
    d = tmp_path / "pkg" / "payload"; d.mkdir(parents=True); return tmp_path / "pkg"

def _layout(tmp_path):
    root = tmp_path / "pf"; root.mkdir(); return InstallLayout(root, tmp_path / "pd")

def test_replace_tree_replaces_wholesale(tmp_path):
    pkg = _pkg(tmp_path); lay = _layout(tmp_path)
    (pkg / "payload" / "webroot").mkdir(); (pkg / "payload" / "webroot" / "new.html").write_text("N", encoding="utf-8")
    lay.webroot.mkdir(); (lay.webroot / "old.html").write_text("O", encoding="utf-8")
    apply.apply_component(pkg, Component("webroot", "replace-tree", "x"), lay)
    assert (lay.webroot / "new.html").exists()
    assert not (lay.webroot / "old.html").exists()

def test_merge_tree_keeps_existing(tmp_path):
    pkg = _pkg(tmp_path); lay = _layout(tmp_path)
    (pkg / "payload" / "resources").mkdir(); (pkg / "payload" / "resources" / "b.json").write_text("B", encoding="utf-8")
    lay.resources.mkdir(); (lay.resources / "a.json").write_text("A", encoding="utf-8")
    apply.apply_component(pkg, Component("resources", "merge-tree", "x"), lay)
    assert (lay.resources / "a.json").read_text(encoding="utf-8") == "A"
    assert (lay.resources / "b.json").read_text(encoding="utf-8") == "B"

def test_replace_file_swaps_exe(tmp_path):
    pkg = _pkg(tmp_path); lay = _layout(tmp_path)
    (pkg / "payload" / "access-hub.exe").write_bytes(b"NEW")
    lay.exe_path.write_bytes(b"OLD")
    apply.apply_component(pkg, Component("exe", "replace-file", "x", target="access-hub.exe"), lay)
    assert lay.exe_path.read_bytes() == b"NEW"
