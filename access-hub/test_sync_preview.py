from sync_preview import preview_transaction, parse_payload_string

def test_parse_payload_string():
    parsed = parse_payload_string('{"part": "CBF-101GL-DB", "employee": "Sunil", "project": "1"}')
    assert parsed["part"] == "CBF-101GL-DB"
    assert parsed["employee"] == "Sunil"

def test_preview_transaction_success():
    payload = {"part": "CBF-101GL-DB", "employee": "Sunil", "project": "1", "qty": 10}
    res = preview_transaction("mto", payload)
    assert res["transaction_type"] == "mto"
    assert res["target_table"] == "T_MTODocDetails"
    assert res["resolved_fields"]["part_id"]["resolved"] == 2
    assert res["resolved_fields"]["user_id"]["resolved"] == 4
    assert res["resolved_fields"]["project_id"]["resolved"] == 1
    assert res["would_succeed"] is True
    assert len(res["unresolved_fields"]) == 0

def test_preview_transaction_unresolved():
    payload = {"part": "UNKNOWN_PART", "employee": "UNKNOWN_USER", "project": "UNKNOWN_PROJECT"}
    res = preview_transaction("mto", payload)
    assert res["would_succeed"] is False
    assert "item_0_part_id" in res["unresolved_fields"]
    assert "user_id" in res["unresolved_fields"]
    assert "project_id" in res["unresolved_fields"]

def test_preview_transaction_multi_item_success():
    payload = {
        "employee": "Sunil",
        "project": "1",
        "items": [
            {"part": "CBF-101GL-DB", "qty": 5},
            {"part": "CBF-101GR-BL", "qty": 3}
        ]
    }
    res = preview_transaction("mto", payload)
    assert res["transaction_type"] == "mto"
    assert res["target_table"] == "T_MTODocDetails"
    assert res["resolved_fields"]["user_id"]["resolved"] == 4
    assert res["resolved_fields"]["project_id"]["resolved"] == 1
    assert res["resolved_fields"]["item_0_part_id"]["resolved"] == 2
    assert res["resolved_fields"]["item_1_part_id"]["resolved"] == 1191
    assert res["would_succeed"] is True
    assert len(res["unresolved_fields"]) == 0

def test_preview_transaction_multi_item_partial_failure():
    payload = {
        "employee": "Darshil",
        "project": "2020-0101-12",
        "items": [
            {"part": "CBF-101GL-DB", "qty": 5},
            {"part": "INVALID_PART_XYZ", "qty": 3}
        ]
    }
    res = preview_transaction("mto", payload)
    assert res["resolved_fields"]["user_id"]["resolved"] == 10
    assert res["resolved_fields"]["project_id"]["resolved"] == 2493
    assert res["resolved_fields"]["item_0_part_id"]["resolved"] == 2
    assert res["resolved_fields"]["item_1_part_id"]["resolved"] is None
    assert "item_1_part_id" in res["unresolved_fields"]
    assert res["would_succeed"] is False

if __name__ == "__main__":
    test_parse_payload_string()
    test_preview_transaction_success()
    test_preview_transaction_unresolved()
    test_preview_transaction_multi_item_success()
    test_preview_transaction_multi_item_partial_failure()
    print("All sync_preview unit tests passed!")
