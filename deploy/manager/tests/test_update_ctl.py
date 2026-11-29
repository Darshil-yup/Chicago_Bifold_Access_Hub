import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from hub_manager import update_ctl


def _pkg(tmp_path, version="1.6.21", min_version="1.5.0", with_sha=True, name="AccessHub-Update-1.6.21.hubpkg"):
    pkg = tmp_path / name
    with zipfile.ZipFile(pkg, "w") as z:
        z.writestr("manifest.json", json.dumps({"schema": 1, "product": "chicago-bifold-hub", "version": version, "min_version": min_version,
                                                "description": "Test update", "created": "", "components": []}))
    if with_sha:
        (tmp_path / name.replace(".hubpkg", ".sha256")).write_text(hashlib.sha256(pkg.read_bytes()).hexdigest() + "  " + name + "\n")
    return pkg


def test_find_package_takes_the_hubpkg_next_to_the_exe(tmp_path):
    assert update_ctl.find_package(tmp_path) is None
    pkg = _pkg(tmp_path)
    assert update_ctl.find_package(tmp_path) == pkg


def test_read_package_info(tmp_path):
    info = update_ctl.read_package_info(_pkg(tmp_path))
    assert (info.version, info.min_version, info.description, info.checksum_ok) == ("1.6.21", "1.5.0", "Test update", True)


def test_checksum_mismatch_is_reported(tmp_path):
    pkg = _pkg(tmp_path)
    (tmp_path / "AccessHub-Update-1.6.21.sha256").write_text("0" * 64 + "  x\n")
    assert update_ctl.read_package_info(pkg).checksum_ok is False
    sub = tmp_path / "sub"
    sub.mkdir()
    assert update_ctl.read_package_info(_pkg(sub, with_sha=False)).checksum_ok is None


@pytest.mark.parametrize("installed,expect", [("1.6.20", None), ("1.6.21", None), ("1.6.22", "older"), ("1.4.0", "needs")])
def test_check_can_update(tmp_path, installed, expect):
    msg = update_ctl.check_can_update(update_ctl.read_package_info(_pkg(tmp_path)), installed)
    assert (msg is None) if expect is None else (expect in msg.lower())


def test_stage_package_copies_and_verifies(tmp_path):
    src = tmp_path / "src"; src.mkdir(); dst = tmp_path / "dst"
    pkg = _pkg(src)
    staged = update_ctl.stage_package(pkg, dst)
    assert staged.parent == dst and staged.read_bytes() == pkg.read_bytes() and (dst / "AccessHub-Update-1.6.21.sha256").exists()


def test_stage_package_refuses_a_corrupt_copy(tmp_path):
    src = tmp_path / "src"; src.mkdir(); pkg = _pkg(src)
    (src / "AccessHub-Update-1.6.21.sha256").write_text("f" * 64 + "  x\n")
    with pytest.raises(ValueError, match="checksum"):
        update_ctl.stage_package(pkg, tmp_path / "dst")


def test_run_update_passes_progress_as_events_and_summarises(tmp_path):
    class Res:
        ok, from_version, to_version, message, rolled_back = True, "1.6.20", "1.6.21", "Updated 1.6.20 -> 1.6.21", False

    class Layout:
        history_log = Path("C:/x/history.log")

    def fake_apply(pkg, layout, progress=None):
        progress("verify", "running"); progress("verify", "ok"); progress("done", "ok")
        return Res()

    events = []
    out = update_ctl.run_update(tmp_path / "p.hubpkg", Layout(), events.append, apply=fake_apply)
    assert [e["step"] for e in events] == ["verify", "verify", "done"] and events[0] == {"step": "verify", "state": "running", "detail": ""}
    assert out == {"ok": True, "from": "1.6.20", "to": "1.6.21", "message": "Updated 1.6.20 -> 1.6.21", "rolled_back": False, "log": str(Layout.history_log)}


def test_find_package_picks_the_highest_version_not_the_last_name(tmp_path):
    _pkg(tmp_path, "1.6.9", name="AccessHub-Update-1.6.9.hubpkg")
    high = _pkg(tmp_path, "1.6.21", name="AccessHub-Update-1.6.21.hubpkg")
    assert update_ctl.find_package(tmp_path) == high


def test_find_package_ignores_files_it_cannot_read(tmp_path):
    good = _pkg(tmp_path, "1.6.3", name="AccessHub-Update-1.6.3.hubpkg")
    (tmp_path / "AccessHub-Update-9.9.9.hubpkg").write_bytes(b"not a zip")
    assert update_ctl.find_package(tmp_path) == good
    (tmp_path / "AccessHub-Update-1.6.3.hubpkg").unlink()
    assert update_ctl.find_package(tmp_path) is None


def test_checksum_file_with_a_bom_is_read(tmp_path):
    pkg = _pkg(tmp_path, with_sha=False)
    digest = hashlib.sha256(pkg.read_bytes()).hexdigest()
    (tmp_path / "AccessHub-Update-1.6.21.sha256").write_bytes(b"\xef\xbb\xbf" + (digest + "  x\n").encode())
    assert update_ctl.read_package_info(pkg).checksum_ok is True


def test_read_package_info_explains_a_file_that_is_not_a_package(tmp_path):
    bad = tmp_path / "x.hubpkg"
    bad.write_bytes(b"junk")
    with pytest.raises(ValueError, match="This update file is not valid"):
        update_ctl.read_package_info(bad)
    nomani = tmp_path / "y.hubpkg"
    with zipfile.ZipFile(nomani, "w") as z:
        z.writestr("other.txt", "x")
    with pytest.raises(ValueError, match="This update file is not valid"):
        update_ctl.read_package_info(nomani)


def test_staging_a_package_without_a_checksum_removes_a_stale_checksum(tmp_path):
    src = tmp_path / "src"; src.mkdir(); dst = tmp_path / "dst"; dst.mkdir()
    pkg = _pkg(src, with_sha=False)
    (dst / "AccessHub-Update-1.6.21.sha256").write_text("0" * 64 + "  old\n")
    staged = update_ctl.stage_package(pkg, dst)
    assert not (dst / "AccessHub-Update-1.6.21.sha256").exists() and staged.exists()
