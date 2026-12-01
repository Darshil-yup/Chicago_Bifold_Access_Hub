"""Replace / remove a part's picture; and the parts list and part card agree on which parts have one."""
import pytest
from fastapi.testclient import TestClient

import config
import part_routes
import parts_access as pa
from main import app
from mirror import images
from mirror.images import ImageResolver, has_picture
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/parts"
JPG = b"\xff\xd8\xff\xe0" + b"j" * 40
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 32


@pytest.fixture()
def env(tmp_path, monkeypatch):
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    pa.set_backend(pa.MemoryBackend())
    pics = tmp_path / "Part Images"
    pics.mkdir()
    monkeypatch.setattr(config, "PART_IMAGE_BASE_DIR", str(pics))
    monkeypatch.setattr(images, "_resolver", ImageResolver(cache_dir=str(tmp_path / "cache"), base_dir=str(pics)))
    monkeypatch.setattr(part_routes, "mirror_store", lambda: store)
    store.set_meta("part_lookups", {"types": [{"id": 4, "name": "Hardware"}], "vendors": [{"id": 93, "name": "Acme"}], "uoms": []})
    yield store, pics
    pa.set_backend(None)


def _make(store, cbf, vendor_part=""):
    r = client.post(BASE, json={"values": {"cbf_part_no": cbf, "part_type_id": 4, "vendor_id": 93, "vendor_part_no": vendor_part or None}})
    assert r.status_code == 200, r.text
    return r.json()


def _up(pid, data=JPG, name="x.jpg"):
    return client.post(f"{BASE}/{pid}/picture", files={"file": (name, data, "image/jpeg")})


def test_upload_saves_cbf_named_file_records_it_and_marks_the_card(env):
    store, pics = env
    p = _make(store, "CBF-1")
    r = _up(p["id"])
    assert r.status_code == 200, r.text
    assert (pics / "CBF-1.jpg").read_bytes() == JPG
    assert r.json()["has_image"] is True
    assert store.get_part_card(p["id"])["has_image"] is True


def test_reupload_keeps_the_old_picture_in_removed_and_drops_an_older_file_type(env):
    store, pics = env
    p = _make(store, "CBF-1")
    (pics / "CBF-1.png").write_bytes(PNG)                      # an older picture of this part under another type
    assert _up(p["id"]).status_code == 200
    assert not (pics / "CBF-1.png").exists() and (pics / "CBF-1.jpg").read_bytes() == JPG
    assert _up(p["id"], JPG + b"2").status_code == 200          # same type again: the previous one is copied aside
    assert (pics / "CBF-1.jpg").read_bytes() == JPG + b"2"
    assert len(list((pics / "_removed").iterdir())) == 2


def test_a_file_that_is_not_a_picture_is_refused(env):
    store, pics = env
    p = _make(store, "CBF-1")
    r = _up(p["id"], b"%PDF-1.4 not a picture", "evil.jpg")
    assert r.status_code == 415 and not list(pics.iterdir())
    assert _up(p["id"], b"").status_code == 422


def test_remove_clears_the_name_and_moves_the_file(env):
    store, pics = env
    p = _make(store, "CBF-1")
    _up(p["id"])
    r = client.delete(f"{BASE}/{p['id']}/picture")
    assert r.status_code == 200 and r.json()["has_image"] is False
    assert not (pics / "CBF-1.jpg").exists() and len(list((pics / "_removed").iterdir())) == 1


def test_remove_refuses_when_another_part_shares_the_file(env):
    store, pics = env
    a, b = _make(store, "E2669-1P", "E2669"), _make(store, "E2669-BL", "E2669")
    (pics / "E2669.jpg").write_bytes(JPG)                      # filed under the vendor part number both parts have
    r = client.delete(f"{BASE}/{a['id']}/picture")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "shared_picture" and (pics / "E2669.jpg").exists()
    assert _up(a["id"]).status_code == 200                      # a part-specific picture can still be added; the shared file stays for the other part
    assert (pics / "E2669.jpg").exists()


def test_vendor_named_file_used_by_one_part_only_is_its_own(env):
    store, pics = env
    a = _make(store, "CBF-9", "ST25100")
    (pics / "ST25100.jpg").write_bytes(JPG)
    assert client.delete(f"{BASE}/{a['id']}/picture").status_code == 200
    assert not (pics / "ST25100.jpg").exists()


def test_a_part_without_a_number_or_an_unreachable_folder_is_refused(env, monkeypatch):
    store, pics = env
    p = _make(store, "CBF-1")
    monkeypatch.setattr(config, "PART_IMAGE_BASE_DIR", str(pics / "no" / "such"))
    assert _up(p["id"]).status_code == 503


def test_list_and_card_agree_on_vendor_named_pictures():
    stems = {"e2669", "cbf101"}
    assert has_picture("E2669-1P", "E2669", "", stems) is True      # filed under the vendor part number
    assert has_picture("CBF-101", "", "", stems) is True            # same name written a little differently
    assert has_picture("CBF-7", "X1", "", stems) is False
    assert has_picture("CBF-7", "", "Trolley.jpg", stems | {"trolley"}) is True   # PartPicture names a file that is in the folder
    assert has_picture("CBF-7", "", "Trolley.jpg", stems) is False      # ...and one that is not there does not count (so a removed picture stays removed)
    assert has_picture("CBF-7", "", "", None) is False and has_picture("CBF-7", "", "a.jpg", None) is True


def test_remove_of_a_picture_named_in_partpicture_sticks(env):
    store, pics = env
    p = _make(store, "CBF-110")
    (pics / "Trolley.jpg").write_bytes(JPG)
    pa._be(None).rows[p["id"]]["part_picture"] = "Trolley.jpg"    # Access names the file; the Hub cannot clear that column
    assert client.delete(f"{BASE}/{p['id']}/picture").status_code == 200
    assert not (pics / "Trolley.jpg").exists()
    assert store.get_part_card(p["id"])["has_image"] is False
    assert has_picture("CBF-110", "", "Trolley.jpg", set()) is False
