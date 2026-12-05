"""Contact documents: upload, list, download, delete. Files go to a tmp base folder; Access is MemoryBackend."""
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config
import contact_documents as cd
import contact_routes
import contacts_access as ca
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/contacts"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    mem = ca.MemoryBackend()
    ca.set_backend(mem)
    base = tmp_path / "Contact"
    base.mkdir()
    monkeypatch.setenv("CONTACT_DOC_BASE_DIR", str(base))
    monkeypatch.setattr(contact_routes, "mirror_store", lambda: store)
    monkeypatch.setattr(contact_routes, "active_worker_for", lambda cid: None)
    monkeypatch.setattr(contact_routes, "hub_references", lambda cid: [])
    cid = ca.create_contact({"contact_type": "Vendor", "company": "Acme Supply"})["id"]
    yield cid, base, mem
    ca.set_backend(None)


def _up(cid, name="quote.pdf", data=b"hello", ctype="application/pdf"):
    return client.post(f"{BASE}/{cid}/documents", files={"file": (name, data, ctype)})


def test_upload_writes_the_file_then_lists_it(env):
    cid, base, _ = env
    r = _up(cid)
    assert r.status_code == 200, r.text
    item = r.json()
    assert item["name"] == "quote.pdf" and item["size"] == 5 and item["added_by"] == "Hub (owner)" and item["added"]
    assert (base / "Vendor" / "Acme Supply" / str(cid) / "quote.pdf").read_bytes() == b"hello"
    lst = client.get(f"{BASE}/{cid}/documents").json()
    assert lst["available"] is True and lst["reason"] is None
    assert [(i["id"], i["name"], i["size"]) for i in lst["items"]] == [(item["id"], "quote.pdf", 5)]


def test_the_row_stores_the_full_path_inside_the_base_folder(env):
    cid, base, mem = env
    _up(cid)
    (row,) = mem.docs.values()
    assert row["contact_id"] == cid and row["path"] == str(base / "Vendor" / "Acme Supply" / str(cid) / "quote.pdf")


def test_too_big_is_413_and_leaves_nothing(env, monkeypatch):
    cid, base, mem = env
    monkeypatch.setattr(cd, "MAX_BYTES", 10)
    r = _up(cid, data=b"x" * 11)
    assert r.status_code == 413 and r.json()["detail"]["code"] == "too_big"
    assert not list(base.rglob("*.pdf")) and not mem.docs


def test_a_disallowed_extension_is_415(env):
    cid, base, mem = env
    for name in ("run.exe", "page.html", "noext", "x.pdf.exe"):
        r = _up(cid, name=name)
        assert r.status_code == 415 and r.json()["detail"]["code"] == "bad_type", name
    assert not mem.docs


@pytest.mark.parametrize("raw,saved", [
    ("../../evil.pdf", "evil.pdf"), ("..\\..\\evil.pdf", "evil.pdf"), ("C:\\Windows\\hosts.txt", "hosts.txt"),
    ("a<b>c:d|e?.pdf", "abcde.pdf"), ("CON.pdf", "_CON.pdf"), ("nul.txt", "_nul.txt"), ("report ..pdf", "report ..pdf"),
])
def test_names_are_sanitised_and_stay_inside_the_contact_folder(env, raw, saved):
    cid, base, _ = env
    r = _up(cid, name=raw)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == saved
    assert (base / "Vendor" / "Acme Supply" / str(cid) / saved).is_file()
    assert not (base.parent / "evil.pdf").exists()


def test_a_name_with_nothing_left_is_refused(env):
    cid, _, _ = env
    assert _up(cid, name="..").status_code in (415, 422)


def test_a_long_name_is_shortened_keeping_its_extension(env):
    cid, base, _ = env
    r = _up(cid, name="a" * 400 + ".pdf")
    assert r.status_code == 200 and r.json()["name"].endswith(".pdf") and len(r.json()["name"]) <= 120


def test_same_name_gets_a_numbered_suffix(env):
    cid, base, _ = env
    assert _up(cid, data=b"1").json()["name"] == "quote.pdf"
    assert _up(cid, data=b"2").json()["name"] == "quote (2).pdf"
    assert _up(cid, data=b"3").json()["name"] == "quote (3).pdf"
    assert (base / "Vendor" / "Acme Supply" / str(cid) / "quote.pdf").read_bytes() == b"1"
    assert (base / "Vendor" / "Acme Supply" / str(cid) / "quote (3).pdf").read_bytes() == b"3"


def test_download_streams_the_bytes_with_the_stored_name(env):
    cid, _, _ = env
    d = _up(cid, name="Spec Sheet.pdf", data=b"%PDF-1.4 abc").json()
    r = client.get(f"{BASE}/{cid}/documents/{d['id']}/download")
    assert r.status_code == 200 and r.content == b"%PDF-1.4 abc"
    assert r.headers["content-type"].startswith("application/pdf")
    cdh = r.headers["content-disposition"]
    assert cdh.startswith("attachment") and 'filename="Spec Sheet.pdf"' in cdh
    assert "filename*=UTF-8''Spec%20Sheet.pdf" in cdh and "{" not in cdh


def test_download_refuses_a_row_that_points_outside_the_base(env, tmp_path):
    cid, base, mem = env
    secret = tmp_path / "secret.txt"
    secret.write_text("nope")
    d = _up(cid).json()
    mem.docs[d["id"]]["path"] = str(secret)
    r = client.get(f"{BASE}/{cid}/documents/{d['id']}/download")
    assert r.status_code in (403, 404) and b"nope" not in r.content
    mem.docs[d["id"]]["path"] = str(base / ".." / "secret.txt")
    assert client.get(f"{BASE}/{cid}/documents/{d['id']}/download").status_code in (403, 404)


def test_download_refuses_a_junction_or_symlink_leaving_the_base(env, tmp_path):
    cid, base, mem = env
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.txt").write_text("nope")
    link = base / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    d = _up(cid).json()
    mem.docs[d["id"]]["path"] = str(link / "x.txt")
    assert client.get(f"{BASE}/{cid}/documents/{d['id']}/download").status_code in (403, 404)


def test_a_document_of_another_contact_is_not_found(env):
    cid, _, _ = env
    other = ca.create_contact({"contact_type": "Vendor", "company": "Other Co"})["id"]
    d = _up(cid).json()
    assert client.get(f"{BASE}/{other}/documents/{d['id']}/download").status_code == 404
    assert client.delete(f"{BASE}/{other}/documents/{d['id']}").status_code == 404
    assert client.get(f"{BASE}/{cid}/documents/9999/download").status_code == 404


def test_delete_removes_the_file_and_the_row(env):
    cid, base, mem = env
    d = _up(cid).json()
    r = client.delete(f"{BASE}/{cid}/documents/{d['id']}")
    assert r.status_code == 200 and r.json() == {"deleted": d["id"]}
    assert not (base / "Vendor" / "Acme Supply" / str(cid) / "quote.pdf").exists() and not mem.docs
    assert client.get(f"{BASE}/{cid}/documents").json()["items"] == []


def test_delete_works_when_the_file_is_already_gone(env):
    cid, base, mem = env
    d = _up(cid).json()
    (base / "Vendor" / "Acme Supply" / str(cid) / "quote.pdf").unlink()
    assert client.delete(f"{BASE}/{cid}/documents/{d['id']}").status_code == 200 and not mem.docs


def test_delete_never_removes_a_file_outside_the_base(env, tmp_path):
    cid, base, mem = env
    keep = tmp_path / "keep.txt"
    keep.write_text("keep")
    d = _up(cid).json()
    mem.docs[d["id"]]["path"] = str(keep)
    assert client.delete(f"{BASE}/{cid}/documents/{d['id']}").status_code == 200
    assert keep.exists() and not mem.docs


def test_a_failed_row_insert_removes_the_file(env, monkeypatch):
    cid, base, mem = env

    def boom(*a, **k):
        raise RuntimeError("insert failed")
    monkeypatch.setattr(mem, "add_document", boom)
    with pytest.raises(RuntimeError):
        _up(cid)
    folder = base / "Vendor" / "Acme Supply" / str(cid)
    assert not folder.exists() or not list(folder.glob("*"))


def test_missing_table_says_so_and_refuses_uploads(env):
    cid, base, mem = env
    mem.docs_table = False
    lst = client.get(f"{BASE}/{cid}/documents").json()
    assert lst["available"] is False and lst["items"] == [] and "database update" in lst["reason"]
    r = _up(cid)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "no_documents_table"
    assert "database update" in r.json()["detail"]["message"]
    assert not list(base.rglob("*.pdf"))


def test_unreachable_folder_is_reported_and_upload_refused(env, tmp_path, monkeypatch):
    cid, _, _ = env
    monkeypatch.setenv("CONTACT_DOC_BASE_DIR", str(tmp_path / "nodrive" / "deep" / "Contact"))
    lst = client.get(f"{BASE}/{cid}/documents").json()
    assert lst["available"] is False and "folder" in lst["reason"].lower()
    r = _up(cid)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "folder_unreachable"


def test_unknown_contact_is_404(env):
    assert client.get(f"{BASE}/9999/documents").status_code == 404
    assert _up(9999).status_code == 404


def test_access_down_is_503(env):
    cid, _, mem = env
    mem.down = True
    r = client.get(f"{BASE}/{cid}/documents")
    assert r.status_code == 503 and r.json()["detail"]["code"] == "access_down"


def test_hard_delete_is_refused_while_documents_exist(env):
    cid, _, _ = env
    _up(cid)
    _up(cid, data=b"2")
    r = client.delete(f"{BASE}/{cid}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "referenced"
    wheres = [x["where"] for x in r.json()["detail"]["refs"]]
    assert "Has 2 documents; remove them first or deactivate instead" in wheres
    refs = client.get(f"{BASE}/{cid}/references").json()["refs"]
    assert any("Has 2 documents" in x["where"] for x in refs)


def test_hard_delete_ok_when_the_documents_table_is_absent(env):
    cid, _, mem = env
    mem.docs_table = False
    assert client.delete(f"{BASE}/{cid}").status_code == 200


def test_hard_delete_ok_after_the_documents_are_removed(env):
    cid, _, _ = env
    d = _up(cid).json()
    client.delete(f"{BASE}/{cid}/documents/{d['id']}")
    assert client.delete(f"{BASE}/{cid}").status_code == 200


def test_every_endpoint_needs_the_dashboard_session(env, monkeypatch):
    cid, _, _ = env
    d = _up(cid).json()
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "pw")
    assert client.get(f"{BASE}/{cid}/documents").status_code == 401
    assert _up(cid).status_code == 401
    assert client.get(f"{BASE}/{cid}/documents/{d['id']}/download").status_code == 401
    assert client.delete(f"{BASE}/{cid}/documents/{d['id']}").status_code == 401


# -- base folder ---------------------------------------------------------------

def test_base_dir_prefers_the_environment_setting(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTACT_DOC_BASE_DIR", str(tmp_path))
    assert cd.base_dir() == tmp_path


def test_base_dir_reads_t_directory_and_caches_for_five_minutes(monkeypatch):
    monkeypatch.delenv("CONTACT_DOC_BASE_DIR", raising=False)
    cd._reset_cache()
    calls, now = [], [1000.0]
    monkeypatch.setattr(cd, "_now", lambda: now[0])
    monkeypatch.setattr(cd, "_read_directory_path", lambda: calls.append(1) or r"X:\Docs\Contact")
    assert cd.base_dir() == Path(r"X:\Docs\Contact") and cd.base_dir() == Path(r"X:\Docs\Contact")
    assert len(calls) == 1
    now[0] += 301
    cd.base_dir()
    assert len(calls) == 2
    cd._reset_cache()


def test_base_dir_falls_back_when_t_directory_is_unreachable_or_missing(monkeypatch):
    monkeypatch.delenv("CONTACT_DOC_BASE_DIR", raising=False)
    cd._reset_cache()

    def down():
        raise RuntimeError("no access")
    monkeypatch.setattr(cd, "_read_directory_path", down)
    assert cd.base_dir() == Path(cd.FALLBACK_BASE)
    cd._reset_cache()
    monkeypatch.setattr(cd, "_read_directory_path", lambda: None)
    assert cd.base_dir() == Path(cd.FALLBACK_BASE) and cd.FALLBACK_BASE == r"Z:\Database\Documnts\Contact"
    cd._reset_cache()


@pytest.mark.parametrize("name,ctype", [("a.pdf", "application/pdf"), ("p.png", "image/png"), ("n.txt", "text/plain"), ("t.csv", "text/csv")])
def test_inline_view_for_safe_types(env, name, ctype):
    cid, _, _ = env
    d = _up(cid, name=name, data=b"abc", ctype=ctype).json()
    r = client.get(f"{BASE}/{cid}/documents/{d['id']}/download?inline=1")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("inline")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["content-type"].startswith(ctype)
    # without the flag it is still a download
    assert client.get(f"{BASE}/{cid}/documents/{d['id']}/download").headers["content-disposition"].startswith("attachment")


@pytest.mark.parametrize("name", ["a.zip", "a.docx", "a.msg", "a.eml", "a.xlsx"])
def test_other_allowed_types_never_inline(env, name):
    cid, _, _ = env
    d = _up(cid, name=name, data=b"abc").json()
    r = client.get(f"{BASE}/{cid}/documents/{d['id']}/download?inline=1")
    assert r.headers["content-disposition"].startswith("attachment") and r.headers["x-content-type-options"] == "nosniff"


def test_html_and_exe_like_rows_can_never_be_inline(env):
    cid, base, mem = env
    d = _up(cid).json()
    for bad in ("evil.html", "evil.svg", "evil.exe", "noext"):
        (base / "Vendor" / "Acme Supply" / str(cid) / bad).write_bytes(b"<script>1</script>")
        row = list(mem.docs.values())[0]
        row["name"] = bad
        row["path"] = str(base / "Vendor" / "Acme Supply" / str(cid) / bad)
        r = client.get(f"{BASE}/{cid}/documents/{d['id']}/download?inline=1")
        assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment"), bad


def test_contact_folder_follows_the_clients_layout(tmp_path):
    f = cd.contact_folder
    row = {"id": 93, "contact_type": "Vendor", "company": "Mid-American Glass, Inc", "first_name": "Michelle", "middle_name": "A", "last_name": "Miller"}
    assert f(tmp_path, row) == tmp_path / "Vendor" / "Mid-American Glass, Inc" / "93-Michelle A Miller"
    assert f(tmp_path, {**row, "middle_name": None}).name == "93-Michelle Miller"
    gap = f(tmp_path, {"id": 7, "company": "", "first_name": None})
    assert gap == tmp_path / "No type" / "No company" / "7"
    assert f(tmp_path, {**row, "company": "A/B:Co*"}).parent.name == "A-BCo"      # no character that splits or breaks a Windows path
