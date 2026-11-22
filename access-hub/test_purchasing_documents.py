# access-hub/test_purchasing_documents.py
import purchasing_documents as pdocs


def test_the_environment_overrides_win(monkeypatch, tmp_path):
    monkeypatch.setenv("PURCHASE_DOC_DIR_OVERRIDE", str(tmp_path / "att"))
    monkeypatch.setenv("VENDOR_DOC_DIR_OVERRIDE", str(tmp_path / "ven"))
    assert pdocs.attachments_dir() == tmp_path / "att" and pdocs.vendor_dir() == tmp_path / "ven"


def test_t_directory_is_read_once_per_purpose(monkeypatch):
    monkeypatch.delenv("PURCHASE_DOC_DIR_OVERRIDE", raising=False)
    monkeypatch.delenv("VENDOR_DOC_DIR_OVERRIDE", raising=False)
    calls = []

    def fake(purpose):
        calls.append(purpose)
        return {"Purchase Doc Attachements": r"\\srv\share\Purchase", "Vendor Documents": r"\\srv\share\Vendor"}[purpose]
    monkeypatch.setattr(pdocs, "_read_directory_path", fake)
    pdocs._reset_cache()
    assert str(pdocs.attachments_dir()) == r"\\srv\share\Purchase" and str(pdocs.vendor_dir()) == r"\\srv\share\Vendor"
    pdocs.attachments_dir()
    assert calls == ["Purchase Doc Attachements", "Vendor Documents"]
    pdocs._reset_cache()


def test_unreadable_access_falls_back_to_the_documented_folders(monkeypatch):
    monkeypatch.delenv("PURCHASE_DOC_DIR_OVERRIDE", raising=False)
    monkeypatch.delenv("VENDOR_DOC_DIR_OVERRIDE", raising=False)

    def boom(purpose):
        raise RuntimeError("no access")
    monkeypatch.setattr(pdocs, "_read_directory_path", boom)
    pdocs._reset_cache()
    assert str(pdocs.attachments_dir()) == r"Z:\Database\Documnts\Purchase" and str(pdocs.vendor_dir()) == r"Z:\Database\Vendor"
    pdocs._reset_cache()


def test_free_name_avoids_this_documents_rows_and_files_on_disk(tmp_path):
    (tmp_path / "7 - quote.pdf").write_bytes(b"x")
    assert pdocs.stored_name(7, "quote.pdf") == "7 - quote.pdf"
    assert pdocs.free_name(tmp_path, 7, "quote.pdf", set()) == "quote (2).pdf"
    assert pdocs.free_name(tmp_path, 7, "spec.pdf", {"spec.pdf"}) == "spec (2).pdf"
    assert pdocs.free_name(tmp_path, 8, "quote.pdf", set()) == "quote.pdf"
