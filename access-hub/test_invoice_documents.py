# access-hub/test_invoice_documents.py
import invoice_documents as idocs
import purchasing_documents as pdocs


def test_the_environment_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("INVOICE_DOC_DIR_OVERRIDE", str(tmp_path / "inv"))
    assert idocs.invoice_dir() == tmp_path / "inv"


def test_t_directory_names_the_folder_and_is_read_once(monkeypatch):
    monkeypatch.delenv("INVOICE_DOC_DIR_OVERRIDE", raising=False)
    calls = []

    def fake(purpose):
        calls.append(purpose)
        return r"\\srv\share\Invoice"
    monkeypatch.setattr(pdocs, "_read_directory_path", fake)
    pdocs._reset_cache()
    assert str(idocs.invoice_dir()) == r"\\srv\share\Invoice"
    idocs.invoice_dir()
    assert calls == ["Invoice Documents"]
    pdocs._reset_cache()


def test_no_row_or_no_access_falls_back_to_the_documented_folder(monkeypatch):
    monkeypatch.delenv("INVOICE_DOC_DIR_OVERRIDE", raising=False)
    monkeypatch.setattr(pdocs, "_read_directory_path", lambda purpose: None)       # the tool has not added the row yet
    pdocs._reset_cache()
    assert str(idocs.invoice_dir()) == r"Z:\Database\Invoice"

    def boom(purpose):
        raise RuntimeError("no access")
    monkeypatch.setattr(pdocs, "_read_directory_path", boom)
    pdocs._reset_cache()
    assert str(idocs.invoice_dir()) == r"Z:\Database\Invoice"
    pdocs._reset_cache()


def test_reachable_and_inside_are_the_shared_helpers(tmp_path):
    assert idocs.reachable(tmp_path / "new") and not idocs.reachable(tmp_path / "no" / "such" / "root")
    assert idocs.inside(tmp_path, tmp_path / "a" / "b.pdf") is not None and idocs.inside(tmp_path, tmp_path / ".." / "x.pdf") is None
