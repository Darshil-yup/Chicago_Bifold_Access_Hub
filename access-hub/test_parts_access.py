# access-hub/test_parts_access.py
import pytest

import parts_access as pa
import parts_rules as rules


@pytest.fixture()
def mem():
    m = pa.MemoryBackend()
    pa.set_backend(m)
    yield m
    pa.set_backend(None)


def _new(**kw):
    base = {"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93, "part_description": "Lever handle"}
    base.update(kw)
    return pa.create_part(base)


def test_create_stamps_audit_and_defaults(mem):
    row = _new()
    assert row["id"] == 1 and row["discontinued"] is False
    assert row["created_by"] == "Hub (owner)" == row["modified_by"] and row["date_created"] == row["date_modified"]
    assert row["part_type_id"] == 4 and row["vendor_id"] == 93


def test_create_requires_type_vendor_and_number(mem):
    with pytest.raises(rules.PartError) as e:
        pa.create_part({"part_description": "x"})
    assert set(e.value.fields) == {"part_type_id", "vendor_id", "cbf_part_no"}


def test_duplicate_number_needs_force(mem):
    _new()
    with pytest.raises(pa.DuplicateNumber) as e:
        _new(part_description="again", cbf_part_no="cbf-1101")
    assert [m["id"] for m in e.value.matches] == [1]
    assert pa.create_part({"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93}, force=True)["id"] == 2


def test_update_changes_only_what_was_sent_and_checks_the_stamp(mem):
    row = _new()
    out = pa.update_part(1, {"sales_price": "12.5", "part_description": "Lever handle"}, expected_modified=row["date_modified"])
    assert out["sales_price"] == 12.5 and out["date_modified"] != row["date_modified"]
    with pytest.raises(pa.ConflictError):
        pa.update_part(1, {"sales_price": 9}, expected_modified=row["date_modified"])      # stale stamp


def test_update_unchanged_payload_returns_current_row(mem):
    row = _new()
    assert pa.update_part(1, {"cbf_part_no": "CBF-1101"}, expected_modified=row["date_modified"]) == row


def test_renaming_into_a_duplicate_is_refused_and_moves_document_rows(mem):
    _new()
    b = _new(cbf_part_no="CBF-1102")
    pa.add_document("CBF-1102", "spec.pdf", r"Z:\x\CBF-1102\spec.pdf")
    with pytest.raises(pa.DuplicateNumber):
        pa.update_part(2, {"cbf_part_no": "CBF-1101"}, expected_modified=b["date_modified"])
    pa.update_part(2, {"cbf_part_no": "CBF-1199"}, expected_modified=b["date_modified"])
    assert pa.list_documents("CBF-1102") == [] and [d["name"] for d in pa.list_documents("CBF-1199")] == ["spec.pdf"]


def test_discontinue_and_restore(mem):
    _new()
    assert pa.discontinue(1)["discontinued"] is True
    assert pa.restore(1)["discontinued"] is False


def test_missing_part_is_not_found(mem):
    with pytest.raises(pa.NotFound):
        pa.discontinue(99)


def test_delete_is_refused_when_anything_uses_the_part(mem):
    _new()
    mem.refs[1] = [{"where": "T_PurchaseDocDetails.Part_ID", "count": 3}]
    with pytest.raises(pa.ReferencedError) as e:
        pa.delete_part(1)
    assert e.value.refs[0]["count"] == 3
    mem.refs.clear()
    pa.add_document("CBF-1101", "a.pdf", "p")
    with pytest.raises(pa.ReferencedError):
        pa.delete_part(1)                       # a document counts too
    pa.remove_document("CBF-1101", 1)
    pa.delete_part(1)
    assert mem.rows == {}


def test_delete_fails_safe_when_the_check_cannot_finish(mem):
    _new()
    mem.refs_fail = True
    with pytest.raises(pa.ReferencedError):
        pa.delete_part(1)
    assert 1 in mem.rows


def test_generate_number_uses_existing_numbers_and_the_tubelite_rule(mem):
    _new(cbf_part_no="CBF-1188")
    assert pa.generate_number(4, part_type_name="Hardware") == "CBF-1189"
    assert pa.generate_number(2, part_type_name="Extrusion", vendor_name="Tubelite, Inc", vendor_part_no="E1", finish_code="C2") == "E1-C2"


def test_access_down_is_reported(mem):
    mem.down = True
    with pytest.raises(pa.EmailConfigUnavailable):
        _new()


def test_update_leaves_unsent_fields_unchanged(mem):
    row = _new()
    out = pa.update_part(1, {"sales_price": 7}, expected_modified=row["date_modified"])
    assert out["part_description"] == "Lever handle" and out["cbf_part_no"] == "CBF-1101" and out["sales_price"] == 7


def test_failed_document_rename_puts_the_old_number_back(mem):
    class Bad(pa.MemoryBackend):
        def rename_documents(self, old, new):
            raise RuntimeError("boom")
    bad = Bad()
    pa.set_backend(bad)
    row = _new()
    with pytest.raises(RuntimeError):
        pa.update_part(1, {"cbf_part_no": "CBF-1500"}, expected_modified=row["date_modified"])
    assert bad.rows[1]["cbf_part_no"] == "CBF-1101"


def test_reference_check_and_delete_report_access_down(mem):
    _new()
    mem.down = True
    with pytest.raises(pa.EmailConfigUnavailable):
        pa.list_references(1)
    with pytest.raises(pa.EmailConfigUnavailable):
        pa.delete_part(1)


def test_numbers_the_backend_has_not_shown_yet_still_count(mem, monkeypatch, tmp_path):
    import mirror.store as ms
    store = ms.MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    store.replace_part_cards([{"id": 77, "cbf_part_no": "CBF-1150", "part_type_id": 4, "vendor_id": 93}])
    monkeypatch.setattr(ms, "mirror_store", lambda: store)
    assert pa.generate_number(4, part_type_name="Hardware") == "CBF-1151"
    with pytest.raises(pa.DuplicateNumber):
        _new(cbf_part_no="cbf-1150")


def test_rename_keeps_documents_when_another_part_still_uses_the_old_number(mem):
    _new()
    b = pa.create_part({"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93}, force=True)
    pa.add_document("CBF-1101", "spec.pdf", r"Z:\x\CBF-1101\spec.pdf")
    pa.update_part(2, {"cbf_part_no": "CBF-1199"}, expected_modified=b["date_modified"])
    assert [d["name"] for d in pa.list_documents("CBF-1101")] == ["spec.pdf"] and pa.list_documents("CBF-1199") == []
