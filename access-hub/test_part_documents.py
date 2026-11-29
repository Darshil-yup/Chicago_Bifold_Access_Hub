# access-hub/test_part_documents.py
import part_documents as pd


def test_folder_name_is_a_safe_single_folder(monkeypatch, tmp_path):
    assert pd.folder_name("CBF-1101") == "CBF-1101"
    name = pd.folder_name("E1/3:4*?")
    assert name and not any(ch in name for ch in '/\\:*?"<>|')
    assert pd.folder_name("  ") == ""
    monkeypatch.setattr(pd, "base_dir", lambda: tmp_path)
    assert pd.part_folder("CBF-1101") == tmp_path / "CBF-1101"
    assert pd.part_folder("") is None


def test_base_dir_prefers_the_environment_then_config(monkeypatch, tmp_path):
    monkeypatch.setenv("PART_DOC_DIR_OVERRIDE", str(tmp_path))
    assert pd.base_dir() == tmp_path


def test_base_dir_falls_back_to_the_configured_folder_when_t_directory_is_unreadable(monkeypatch):
    import config
    monkeypatch.delenv("PART_DOC_DIR_OVERRIDE", raising=False)

    def boom():
        raise RuntimeError("no access")
    monkeypatch.setattr(pd, "_read_directory_path", boom)
    pd._reset_cache()
    assert str(pd.base_dir()) == config.PART_DOC_BASE_DIR
    pd._reset_cache()
