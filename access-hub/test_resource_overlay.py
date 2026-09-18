import importlib
from pathlib import Path

def test_resource_path_prefers_overlay(tmp_path, monkeypatch):
    overlay = tmp_path / "resources"; (overlay / "static").mkdir(parents=True)
    monkeypatch.setenv("HUB_RESOURCES_DIR", str(overlay))
    import main; importlib.reload(main)
    assert main._resource_path("static") == overlay / "static"

def test_resource_path_falls_back_to_bundle(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_RESOURCES_DIR", str(tmp_path / "nope"))
    import main; importlib.reload(main)
    # falls back to the module-relative path when overlay does not exist
    assert main._resource_path("templates") == Path(main.__file__).parent / "templates"
