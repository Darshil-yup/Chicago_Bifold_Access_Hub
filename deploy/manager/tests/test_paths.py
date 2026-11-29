from pathlib import Path

from hub_manager import paths


def test_a_mapped_drive_becomes_its_unc_path():
    fake = lambda drive: r"\\FILESERVER\Public" if drive.upper() == "Z:" else None
    assert paths.to_unc(r"Z:\Database\DBMS_be.accdb", resolver=fake) == r"\\FILESERVER\Public\Database\DBMS_be.accdb"


def test_local_unc_and_unknown_drives_are_left_alone():
    fake = lambda drive: None
    assert paths.to_unc(r"C:\Data\x.accdb", resolver=fake) == r"C:\Data\x.accdb"
    assert paths.to_unc(r"\\srv\share\x.accdb", resolver=fake) == r"\\srv\share\x.accdb"
    assert paths.to_unc("", resolver=fake) == ""


def test_stage_dir_is_under_the_public_folder(monkeypatch):
    monkeypatch.setenv("PUBLIC", r"C:\Users\Public")
    assert paths.stage_dir() == Path(r"C:\Users\Public") / "AccessHubUpdate"
