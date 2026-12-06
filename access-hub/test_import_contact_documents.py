"""The contact-documents importer's classification rules (scan() touches no database)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
import import_contact_documents as imp  # noqa: E402


def _tree(tmp_path):
    for rel in ("1/quote.pdf", "1/notes.txt", "1/run.exe", "1/sub/x.pdf", "2/Spec.xlsx", "999/a.pdf", "misc/a.pdf"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    return tmp_path


def test_scan_sorts_files_into_add_already_and_skipped(tmp_path):
    base = _tree(tmp_path)
    done = {os.path.normcase(str(base / "1" / "notes.txt"))}
    plan = imp.scan(base, {1, 2}, done)
    assert sorted((c, n) for c, n, _p, _w in plan["add"]) == [(1, "quote.pdf"), (2, "Spec.xlsx")]
    assert plan["already"] == 1
    why = " | ".join(w for _p, w in plan["skipped"])
    assert ".exe is not allowed" in why and "sub-folder" in why and "no contact with ID 999" in why and "not a contact number" in why


def test_scan_missing_folder_is_empty(tmp_path):
    assert imp.scan(tmp_path / "nope", {1}, set()) == {"add": [], "already": 0, "skipped": []}


def test_scan_reads_the_clients_folder_layout(tmp_path):
    for rel in ("Customer/Acme Inc/7-Ann B Lee/quote.pdf", "Vendor/Bolt Co/12-Bob Ray/spec.xlsx", "Vendor/Bolt Co/notes/x.pdf", "3/old.pdf"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    plan = imp.scan(tmp_path, {3, 7, 12}, set())
    assert sorted((c, n) for c, n, _p, _w in plan["add"]) == [(3, "old.pdf"), (7, "quote.pdf"), (12, "spec.xlsx")]
    assert [w for _p, w in plan["skipped"]] == ["folder name does not start with a contact number"]
