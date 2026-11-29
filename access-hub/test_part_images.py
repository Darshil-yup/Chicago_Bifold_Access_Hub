"""Part pictures: several names in one PartPicture, other picture types, the same name written a little differently."""
import pytest

from mirror import images
from mirror.images import ImageResolver, norm_name, picture_names

JPG = b"\xff\xd8\xff\xe0" + b"j" * 40
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 32
GIF = b"GIF89a" + b"g" * 20


class _Store:
    def __init__(self, parts): self.parts = parts
    def get_part(self, cbf): return self.parts.get(cbf)


def _boom():
    raise RuntimeError("no access in this test")


def _resolver(tmp_path, files, parts):
    base = tmp_path / "Part Images"
    base.mkdir()
    for name, data in files.items():
        (base / name).write_bytes(data)
    return ImageResolver(cache_dir=str(tmp_path / "cache"), base_dir=str(base)), parts


@pytest.fixture(autouse=True)
def no_access(monkeypatch):
    monkeypatch.setattr(images, "_default_conn_factory", _boom)


def _get(tmp_path, monkeypatch, files, parts, cbf):
    r, parts = _resolver(tmp_path, files, parts)
    monkeypatch.setattr(images, "mirror_store", lambda: _Store(parts))
    return r.resolve(cbf, _boom)


def test_the_names_in_one_partpicture_are_split_on_semicolons():
    assert picture_names("Binding Barrel-1.jpg;Binding Barrel-2.jpg") == ["Binding Barrel-1.jpg", "Binding Barrel-2.jpg"]
    assert picture_names("  a.jpg ; ;b.png| c.gif") == ["a.jpg", "b.png", "c.gif"]
    assert picture_names("") == [] and picture_names(None) == []


def test_a_part_with_two_pictures_shows_the_first(tmp_path, monkeypatch):
    got = _get(tmp_path, monkeypatch, {"Binding Barrel-1.jpg": JPG, "Binding Barrel-2.jpg": JPG + b"2"},
               {"CBF-900": {"image_ref": "partpicture:Binding Barrel-1.jpg;Binding Barrel-2.jpg"}}, "CBF-900")
    assert got is not None and got[0] == JPG and got[1] == "image/jpeg"


def test_the_second_picture_is_used_when_the_first_is_missing(tmp_path, monkeypatch):
    got = _get(tmp_path, monkeypatch, {"Sleeve-2.png": PNG},
               {"CBF-901": {"image_ref": "partpicture:Sleeve-1.png;Sleeve-2.png"}}, "CBF-901")
    assert got is not None and got[0] == PNG


@pytest.mark.parametrize("name,data,ctype", [("CBF-902.gif", GIF, "image/gif"), ("CBF-902.webp", b"RIFF" + b"w" * 12, "image/webp"),
                                             ("CBF-902.bmp", b"BM" + b"b" * 12, "image/bmp")])
def test_other_picture_types_are_found(tmp_path, monkeypatch, name, data, ctype):
    got = _get(tmp_path, monkeypatch, {name: data}, {"CBF-902": {}}, "CBF-902")
    assert got is not None and got[0] == data and got[1] == ctype


def test_the_same_name_written_differently_is_still_found(tmp_path, monkeypatch):
    assert norm_name("CBF 101-GL_DB") == norm_name("cbf-101gl-db") == "cbf101gldb"
    got = _get(tmp_path, monkeypatch, {"cbf_101 gl db.JPG": JPG}, {"CBF-101GL-DB": {}}, "CBF-101GL-DB")
    assert got is not None and got[0] == JPG


def test_a_part_with_no_picture_is_none(tmp_path, monkeypatch):
    assert _get(tmp_path, monkeypatch, {"other.jpg": JPG}, {"CBF-999": {}}, "CBF-999") is None


def test_part_numbers_that_differ_only_by_odd_characters_do_not_share_a_cache_entry(tmp_path):
    from mirror.images import _safe_key
    assert _safe_key("A/B") != _safe_key("A_B")
    assert _safe_key("CBF-101") == "CBF-101"
