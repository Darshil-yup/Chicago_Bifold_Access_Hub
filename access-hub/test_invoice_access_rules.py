"""The invoice rules the client edits in Access (types, statuses, status flow, freight classes, help texts): the Hub follows the tables, and the
built-in starting rules apply when a table is missing or empty."""
from decimal import Decimal

import pytest

import invoice_defaults as defaults
import invoice_packages as pk
import invoice_pdf
import invoice_rules as rules

LINES = [{"qty": 2, "unit_price": 500}]


@pytest.fixture(autouse=True)
def _reset():
    yield
    rules.use(None)
    pk.use(None)


def test_with_no_tables_the_built_in_rules_apply():
    rules.use({})
    assert rules.type_names() == tuple(n for n, _, _ in defaults.TYPES) and rules.status_names() == tuple(n for n, _ in defaults.STATUSES)
    assert rules.catalog()["flow"]["Pending"] == ["Paid Partial", "Paid in Full", "Void"] and rules.catalog()["flow"]["Void"] == []


def test_a_renamed_type_is_still_worked_out_by_what_it_behaves_as():
    rules.use({"types": [{"name": "Down payment", "behaves_as": "Deposit", "title": "DOWN PAYMENT"}, {"name": "Balance", "behaves_as": "Final", "title": "BALANCE"},
                         {"name": "Estimate", "behaves_as": "Quote", "title": "ESTIMATE"}]})
    assert rules.totals("Down payment", {}, LINES)["total_due"] == Decimal("500.00")          # half of 1000
    assert rules.totals("Estimate", {"previous_payments": 99}, LINES)["total_due"] == Decimal("1000.00")
    assert rules.totals("Balance", {"previous_payments": 100}, LINES)["total_due"] == Decimal("900.00")
    assert rules.clean({"invoice_type": "balance"})["invoice_type"] == "Balance" and rules.type_title("estimate") == "ESTIMATE"
    with pytest.raises(rules.InvoiceError):
        rules.clean({"invoice_type": "Deposit"})                       # the old name is no longer a type
    assert rules.job_balance([{"invoice_type": "Estimate", "total_due": 5000, "status": "Pending"}, {"invoice_type": "Balance", "total_due": 900,
                                                                                                 "previous_payments": 100, "status": "Pending"}], 0)["invoiced"] == Decimal("1000.00")


def test_the_deposit_percent_is_a_setting_and_an_invoice_can_still_carry_its_own():
    rules.use({}, rules.settings({"invoice_deposit_percent": "30"}))
    assert rules.totals("Deposit", {}, LINES)["total_due"] == Decimal("300.00")
    assert rules.totals("Deposit", {"deposit_percent": 40}, LINES)["total_due"] == Decimal("400.00")
    assert rules.settings({"invoice_deposit_percent": "250"})["deposit_percent"] == Decimal(50)        # over 100 is refused, the default stays


def test_statuses_and_their_flow_come_from_access():
    rules.use({"statuses": [{"name": "Open", "role": "Pending"}, {"name": "Settled", "role": "Paid in Full"}, {"name": "Cancelled", "role": "Void"}],
               "status_flow": [{"from": "Open", "to": "Settled"}, {"from": "Open", "to": "Cancelled"}, {"from": "Settled", "to": "Open"}]})
    assert rules.is_editable({"status": "open"}) and not rules.is_editable({"status": "Settled"})
    rules.check_status("Open", "Settled")
    with pytest.raises(rules.InvoiceError):
        rules.check_status("Cancelled", "Open")
    assert rules.clean({"status": "Draft"})["status"] == "Open" and rules.clean({"status": "paid"})["status"] == "Settled"      # the older words map by role
    assert rules.status_name(rules.PAID) == "Settled"


def test_a_flow_that_fits_no_status_falls_back_to_the_standard_changes():
    rules.use({"statuses": [{"name": "Open", "role": "Pending"}, {"name": "Paid", "role": "Paid in Full"}], "status_flow": [{"from": "x", "to": "y"}]})
    rules.check_status("Open", "Paid")


def test_the_pdf_title_and_quote_sheet_follow_the_type_table():
    rules.use({"types": [{"name": "Estimate", "behaves_as": "Quote", "title": "ESTIMATE"}, {"name": "Bill", "behaves_as": "Final", "title": "BILL"}]})
    assert invoice_pdf.totals_rows({"invoice_type": "Estimate"}, rules.totals("Estimate", {}, LINES))[0][0] == "PROJECT SUBTOTAL"
    assert invoice_pdf.totals_rows({"invoice_type": "Estimate"}, rules.totals("Estimate", {}, LINES))[1] == ("FREIGHT", "TBD")


def test_freight_classes_and_nmfc_come_from_access_and_default_to_the_workbook():
    before = pk.work_out("Panel", 48, 84, 2, 120)
    pk.use({})
    assert pk.work_out("Panel", 48, 84, 2, 120) == before
    rows = [{"density": d, "door": 250, "frame": 250, "glass_over": 250, "glass_under": 250, "door_sub": 7, "frame_sub": 7, "glass_over_sub": 7, "glass_under_sub": 7} for d in range(0, 5)]
    pk.use({"package_types": [{"name": "Panel"}, {"name": "Crate"}], "freight_rows": rows, "freight_generic": [{"from": 0, "class": 400}, {"from": 20, "class": 100}],
            "nmfc_items": [{"type": "Crate", "nmfc": "11111", "text": "CRATED THINGS", "rule": "Door"}]}, {"over_length": 60})
    out = pk.work_out("Crate", 10, 10, 10, 200)
    assert out["rounded_class"] == "250" and out["sub"] == "07" and out["nmfc"] == "11111-07 CRATED THINGS"
    assert pk.work_out("Panel", 10, 10, 10, 200)["nmfc"] is None                    # no row for Panel any more
    assert pk.work_out("Crate", 70, 10, 10, 5)["length_over_96"] is True            # the length limit is a setting (60 here)
    assert pk.work_out("Crate", 10, 10, 10, 200)["density"] >= 20 and pk.work_out("Crate", 10, 10, 10, 200)["freight_class"] == "100"
    assert pk.TYPES == ("Panel", "Crate")


def test_help_texts_come_from_access_over_the_built_in_ones():
    out = rules.help_texts([{"key": "invoice_no", "text": "Our own words"}, {"key": "", "text": "x"}])
    assert out["invoice_no"] == "Our own words" and out["status"] == defaults.HELP["status"]
    assert rules.help_texts(None) == defaults.HELP


def test_every_rule_table_the_hub_reads_is_one_the_upgrade_tool_creates_and_seeds():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import add_invoice_tables_to_access as tool
    import invoice_access as ia
    made = {name for name, *_ in tool.RULE_TABLES}
    for key in ("types", "statuses", "status_flow", "freight_generic", "freight_rows", "nmfc_items", "help"):
        sql = next(s for k, s, *_ in ia.LOOKUPS if k == key)
        table = sql.split("FROM [")[1].split("]")[0]
        assert table in made, key
    for name, ddl, cols, rows in tool.RULE_TABLES:
        assert rows and all(len(r) == len(cols) for r in rows), name
        assert all(f"[{c}]" in ddl for c in cols), name


def test_a_missing_freight_row_uses_the_nearest_lower_density_and_never_crashes():
    rows = [{"density": d, "door": 100 + d, "frame": 100 + d, "glass_over": 100 + d, "glass_under": 100 + d, "door_sub": 1, "frame_sub": 1,
             "glass_over_sub": 1, "glass_under_sub": 1} for d in (0, 5, 10)]          # 1-4 and 6-9 were deleted in Access
    pk.use({"freight_rows": rows})
    assert pk.work_out("Panel", 10, 10, 10, 20)["rounded_class"]       # a density above the last row uses the last row
    out = pk.work_out("Panel", 20, 20, 20, 12)        # density 2: rows 1-4 are gone
    assert 1 <= out["density"] <= 4 and out["rounded_class"] == "100"                   # row 0, the nearest at or below


def test_invoices_saved_under_an_old_type_or_status_name_keep_working_after_a_rename():
    rules.use({"types": [{"name": "Down Payment", "behaves_as": "Deposit", "title": "DOWN PAYMENT"}, {"name": "Final", "behaves_as": "Final", "title": "FINAL INVOICE"}],
               "statuses": [{"name": "Open", "role": "Pending"}, {"name": "Settled", "role": "Paid in Full"}, {"name": "Cancelled", "role": "Void"}]})
    assert rules.totals("Deposit", {}, LINES)["total_due"] == Decimal("500.00")         # still half the project, not worked out like a final
    assert rules.norm_status("Pending") == "Open" and rules.norm_status("Paid in Full") == "Settled"
    assert rules.is_editable({"status": "Pending"}) and not rules.is_editable({"status": "Paid in Full"})
    rules.check_status("Pending", "Settled")                                              # the old word's changes follow the new flow
