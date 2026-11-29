"""The share probe behind /health: "the file exists" is not "this service can use it"."""
import pytest

import access_bridge_test as ab


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    ab._probe_cache.update(at=0.0, path=None, info=None)
    db = tmp_path / "DBMS_be.accdb"
    db.write_bytes(b"x")
    monkeypatch.setenv("ACCESS_DB_PATH", str(db))
    yield db
    ab._probe_cache.update(at=0.0, path=None, info=None)


def test_healthy_share(monkeypatch):
    monkeypatch.setattr(ab, "get_connection", lambda: type("C", (), {"close": lambda s: None})())
    info = ab.probe_access_share(force=True)
    assert info["exists"] and info["can_open"] and info["folder_writable"] and info["error"] is None
    assert info["path_kind"] == "local"


def test_file_present_but_not_openable_is_reported_with_the_reason(monkeypatch):
    def boom():
        raise ab.AccessUnavailable("Could not open: no permission")
    monkeypatch.setattr(ab, "get_connection", boom)
    info = ab.probe_access_share(force=True)
    assert info["exists"] and not info["can_open"] and "no permission" in info["error"]


def test_folder_without_create_rights_names_the_folder_permission_problem(monkeypatch):
    import tempfile

    def denied(*a, **k):
        raise PermissionError(13, "Access is denied")
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", denied)
    monkeypatch.setattr(ab, "get_connection", lambda: type("C", (), {"close": lambda s: None})())
    info = ab.probe_access_share(force=True)
    assert info["folder_writable"] is False
    assert "FOLDER" in info["error"]


def test_missing_file_never_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("ACCESS_DB_PATH", str(tmp_path / "gone.accdb"))
    info = ab.probe_access_share(force=True)
    assert info["exists"] is False and info["can_open"] is False


def test_result_is_cached_so_health_polling_does_not_hammer_access(monkeypatch):
    calls = []
    monkeypatch.setattr(ab, "get_connection",
                        lambda: calls.append(1) or type("C", (), {"close": lambda s: None})())
    ab.probe_access_share(force=True)
    ab.probe_access_share()
    ab.probe_access_share()
    assert len(calls) == 1


def test_unc_and_local_paths_are_classified():
    unc = chr(92) * 2 + "server" + chr(92) + "share" + chr(92) + "DBMS_be.accdb"
    assert ab._path_kind(unc) == "unc"
    assert ab._path_kind(r"C:\Windows\x.accdb") == "local"


def test_a_failing_probe_is_rechecked_within_seconds_not_half_a_minute(monkeypatch):
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise ab.AccessUnavailable("file already in use")
        return type("C", (), {"close": lambda s: None})()

    monkeypatch.setattr(ab, "get_connection", flaky)
    assert ab.probe_access_share(force=True)["can_open"] is False
    ab._probe_cache["at"] -= 6.0                      # 6 s later
    assert ab.probe_access_share()["can_open"] is True and len(calls) == 2
