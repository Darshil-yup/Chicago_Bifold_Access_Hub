# access-hub/test_purchasing_access.py
import pytest

import purchasing_access as pa
import purchasing_rules as rules

HEAD = {"doc_type_id": 3, "doc_no": "PO260001", "doc_date": "2026-11-22", "project_id": 1164, "billing_id": 1816, "shipping_id": 1817,
        "vendor_id": 93, "status": "Open"}


@pytest.fixture()
def mem():
    m = pa.MemoryBackend()
    pa.set_backend(m)
    yield m
    pa.set_backend(None)


def _old(mem, doc_id, **kw):
    """A document as Access holds it, written by something other than the Hub."""
    row = {k: None for k in rules.KEYS}
    row.update(id=doc_id, date_created=None, date_modified=None, created_by=None, modified_by=None)
    row.update(kw)
    mem.docs[doc_id] = row


def test_create_needs_the_access_form_fields_and_sets_ref_po(mem):
    with pytest.raises(rules.PurchaseError) as e:
        pa.create_doc({"doc_no": "PO260001"})
    assert "vendor_id" in e.value.fields and "status" not in e.value.fields      # status defaults to Open
    row = pa.create_doc(HEAD)
    assert row["id"] == 1 and row["ref_po"] == "PO260001" and row["status"] == "Open" and row["created_by"] == "Hub (owner)"
    assert row["doc_date"] == "2026-11-22T00:00:00"


def test_a_po_number_already_used_needs_force_but_vendor_numbers_may_repeat(mem):
    pa.create_doc(HEAD)
    with pytest.raises(pa.DuplicateNumber) as e:
        pa.create_doc({**HEAD, "doc_no": "po260001"})
    assert [m["id"] for m in e.value.matches] == [1]
    assert pa.create_doc({**HEAD, "doc_no": "PO260001"}, force=True)["id"] == 2
    invoice = {**HEAD, "doc_type_id": 7, "doc_no": "1036717"}
    pa.create_doc(invoice)
    assert pa.create_doc(invoice)["doc_no"] == "1036717"


def test_next_number_is_only_for_po_and_qr(mem):
    from datetime import date
    pa.create_doc({**HEAD, "doc_no": "PO260007"})
    assert pa.next_number(3, today=date(2026, 11, 22)) == "PO260008"
    assert pa.next_number(1, today=date(2026, 11, 22)) == "QR260008"
    with pytest.raises(rules.PurchaseError):
        pa.next_number(7)


def test_update_sends_only_changes_checks_the_stamp_and_refuses_clearing_a_required_field(mem):
    row = pa.create_doc(HEAD)
    assert pa.update_doc(1, {"doc_no": "PO260001", "doc_date": "2026-11-22"}, expected_modified=row["date_modified"]) == row
    out = pa.update_doc(1, {"notes": "Call before delivery"}, expected_modified=row["date_modified"])
    assert out["notes"] == "Call before delivery" and out["date_modified"] != row["date_modified"]
    with pytest.raises(pa.ConflictError):
        pa.update_doc(1, {"notes": "x"}, expected_modified=row["date_modified"])
    with pytest.raises(rules.PurchaseError) as e:
        pa.update_doc(1, {"billing_id": ""}, expected_modified=out["date_modified"])
    assert set(e.value.fields) == {"billing_id"}


def test_an_old_document_without_a_billing_address_can_still_be_edited(mem):
    _old(mem, 9, doc_type_id=7, doc_no="V1", vendor_id=93)
    assert pa.update_doc(9, {"notes": "paid"}, expected_modified=None)["notes"] == "paid"


def test_receiving_records_are_read_only(mem):
    _old(mem, 5, doc_type_id=6, doc_no="RCV-20261010222657")
    with pytest.raises(pa.ReadOnlyDoc):
        pa.update_doc(5, {"notes": "x"}, expected_modified=None)
    with pytest.raises(pa.ReadOnlyDoc):
        pa.save_lines(5, [], expected_modified=None)
    with pytest.raises(pa.ReadOnlyDoc):
        pa.delete_doc(5)
    with pytest.raises(rules.PurchaseError):
        pa.create_doc({**HEAD, "doc_type_id": 6, "doc_no": "RCV-1"})


def test_save_lines_adds_edits_reorders_and_removes_in_one_go(mem):
    row = pa.create_doc(HEAD)
    doc, lines = pa.save_lines(1, [{"part_id": 2, "qty": 6, "unit_price": 4.5}, {"part_id": 3, "qty": "2", "size": "36x80"}],
                               expected_modified=row["date_modified"])
    assert [(ln["item_no"], ln["ext_price"], ln["part_status"]) for ln in lines] == [(1, 27.0, "Open"), (2, None, "Open")]
    assert doc["date_modified"] != row["date_modified"]                  # the header carries the version of the line set too
    a, b = lines
    doc, lines = pa.save_lines(1, [{"id": b["id"], "unit_price": 10}, {"part_id": 4, "qty": 1, "unit_price": 1}],
                               expected_modified=doc["date_modified"], removed=[a["id"]])
    assert [(ln["item_no"], ln["part_id"], ln["ext_price"]) for ln in lines] == [(2, 3, 20.0), (3, 4, 1.0)]   # no renumbering, new after max
    assert all(ln["id"] != a["id"] for ln in lines)


def test_lines_need_the_current_version_and_known_line_ids(mem):
    row = pa.create_doc(HEAD)
    doc, lines = pa.save_lines(1, [{"part_id": 2, "qty": 1}], expected_modified=row["date_modified"])
    with pytest.raises(pa.ConflictError):
        pa.save_lines(1, [], expected_modified=row["date_modified"])
    with pytest.raises(pa.ConflictError):
        pa.save_lines(1, [{"id": 999, "qty": 2}], expected_modified=doc["date_modified"])
    with pytest.raises(pa.ConflictError):
        pa.save_lines(1, [{"id": lines[0]["id"]}, {"id": lines[0]["id"]}], expected_modified=doc["date_modified"])


def test_line_errors_name_the_line_and_the_field(mem):
    row = pa.create_doc(HEAD)
    with pytest.raises(rules.PurchaseError) as e:
        pa.save_lines(1, [{"part_id": 2, "qty": 1}, {"qty": "x"}], expected_modified=row["date_modified"])
    assert e.value.fields == {"lines.1.qty": "Must be a whole number"}
    with pytest.raises(rules.PurchaseError) as e:
        pa.save_lines(1, [{"size": "x"}], expected_modified=row["date_modified"])
    assert set(e.value.fields) == {"lines.0.part_id", "lines.0.qty"}
    assert pa.list_lines(1) == []


def test_untouched_lines_keep_their_old_values_and_a_changed_one_loses_a_bad_status(mem):
    row = pa.create_doc(HEAD)
    doc, lines = pa.save_lines(1, [{"part_id": 2, "qty": 1}, {"part_id": 3, "qty": 1}], expected_modified=row["date_modified"])
    for ln in mem.lines.values():
        ln.update(part_status="#N/A", ext_price=99.0)
    doc, lines = pa.save_lines(1, [{"id": lines[0]["id"], "qty": 5}, {"id": lines[1]["id"]}], expected_modified=doc["date_modified"])
    assert [(ln["qty"], ln["part_status"], ln["ext_price"]) for ln in lines] == [(5, None, None), (1, "#N/A", 99.0)]


def test_an_unchanged_line_set_writes_nothing(mem):
    row = pa.create_doc(HEAD)
    doc, lines = pa.save_lines(1, [{"part_id": 2, "qty": 1}], expected_modified=row["date_modified"])
    again, same = pa.save_lines(1, [{"id": lines[0]["id"], "qty": "1"}], expected_modified=doc["date_modified"])
    assert again["date_modified"] == doc["date_modified"] and same == lines


def test_a_failed_line_write_leaves_the_old_lines(mem):
    row = pa.create_doc(HEAD)
    doc, _ = pa.save_lines(1, [{"part_id": 2, "qty": 1}], expected_modified=row["date_modified"])
    mem.fail_lines = True
    with pytest.raises(RuntimeError):
        pa.save_lines(1, [{"part_id": 3, "qty": 2}], expected_modified=doc["date_modified"])
    assert [ln["part_id"] for ln in pa.list_lines(1)] == [2]


def test_delete_is_refused_while_lines_attachments_or_other_documents_use_it(mem):
    row = pa.create_doc(HEAD)
    doc, _ = pa.save_lines(1, [{"part_id": 2, "qty": 1}], expected_modified=row["date_modified"])
    with pytest.raises(pa.ReferencedError) as e:
        pa.delete_doc(1)
    assert e.value.refs[0]["where"].startswith("1 line;")
    pa.save_lines(1, [], expected_modified=doc["date_modified"], removed=[ln["id"] for ln in pa.list_lines(1)])
    f = pa.add_file(1, "quote.pdf", r"C:\x\1 - quote.pdf")
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(1)
    pa.remove_file(1, f["id"])
    pa.create_doc({**HEAD, "doc_type_id": 7, "doc_no": "INV-9", "ref_po": "PO260001"})
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(1)
    pa.delete_doc(2)
    pa.delete_doc(1)
    assert mem.docs == {}


def test_delete_fails_safe_and_access_down_is_reported(mem):
    pa.create_doc(HEAD)
    mem.refs_fail = True
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(1)
    assert 1 in mem.docs
    mem.refs_fail = False
    mem.down = True
    with pytest.raises(pa.EmailConfigUnavailable):
        pa.list_references(1)


def test_attachment_rows_round_trip(mem):
    pa.create_doc(HEAD)
    f = pa.add_file(1, "quote.pdf", r"C:\x\1 - quote.pdf")
    assert pa.count_files(1) == 1 and pa.get_file(1, f["id"])["name"] == "quote.pdf"
    with pytest.raises(pa.NotFound):
        pa.get_file(2, f["id"])
    pa.remove_file(1, f["id"])
    assert pa.list_files(1) == []


def test_attachments_cannot_touch_receiving_records_or_missing_documents(mem):
    _old(mem, 5, doc_type_id=6, doc_no="RCV-20261010222657")
    f = mem.add_file(5, "a.pdf", r"C:\x\a.pdf")
    with pytest.raises(pa.ReadOnlyDoc):
        pa.add_file(5, "b.pdf", r"C:\x\b.pdf")
    with pytest.raises(pa.ReadOnlyDoc):
        pa.remove_file(5, f["id"])
    assert mem.count_files(5) == 1
    with pytest.raises(pa.NotFound):
        pa.add_file(99, "c.pdf", r"C:\x\c.pdf")


def test_sql_never_names_the_attachment_column_or_the_password():
    assert "[Documents]" not in pa.SELECT_SQL and "Password" not in " ".join(sql for _, sql, _, _ in pa.LOOKUPS)


def _two_lines(mem):
    row = pa.create_doc(HEAD)
    return pa.save_lines(1, [{"part_id": 2, "qty": 1}, {"part_id": 3, "qty": 1}], expected_modified=row["date_modified"])


def test_a_line_added_in_access_meanwhile_survives_a_save_that_did_not_send_it(mem):
    doc, (a, b) = _two_lines(mem)
    extra = mem.save_lines(1, [], {}, [{"part_id": 9, "qty": 4, "item_no": 3}], "Access user")[1][-1]
    doc, lines = pa.save_lines(1, [{"id": a["id"], "qty": 7}, {"id": b["id"]}, {"part_id": 5, "qty": 1}],
                               expected_modified=pa.require_doc(1)["date_modified"])
    assert extra["id"] in [ln["id"] for ln in lines]
    assert [ln["item_no"] for ln in lines] == [1, 2, 3, 4]       # the new line goes after the highest existing Item_No


def test_only_listed_removed_lines_are_deleted_and_unknown_ids_are_ignored(mem):
    doc, (a, b) = _two_lines(mem)
    doc, lines = pa.save_lines(1, [{"id": b["id"]}], expected_modified=doc["date_modified"], removed=[a["id"], 9999])
    assert [ln["id"] for ln in lines] == [b["id"]]


def test_a_line_both_sent_and_removed_is_a_conflict(mem):
    doc, (a, b) = _two_lines(mem)
    with pytest.raises(pa.ConflictError):
        pa.save_lines(1, [{"id": a["id"]}], expected_modified=doc["date_modified"], removed=[a["id"]])


def test_two_concurrent_creates_with_the_same_number_yield_one_success(mem):
    import threading
    import time
    orig = mem.insert_doc

    def slow(values, user):                      # widen the window between the number check and the insert
        time.sleep(0.05)
        return orig(values, user)
    mem.insert_doc = slow
    out = []

    def go():
        try:
            out.append(pa.create_doc(HEAD))
        except pa.DuplicateNumber as e:
            out.append(e)
    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum(isinstance(x, dict) for x in out) == 1 and sum(isinstance(x, pa.DuplicateNumber) for x in out) == 1
