# access-hub/test_load_hardware_prices.py
import shutil
from pathlib import Path

import openpyxl
import pytest

from tools import load_hardware_prices as lh

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")


def _book(tmp_path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = lh.SHEET
    for r, (sku, weight, price) in enumerate(rows, lh.FIRST_ROW):
        ws.cell(r, 2, sku)
        ws.cell(r, 8, weight)
        ws.cell(r, 10, price)
    ws.cell(30, 2, "Package Options")
    path = tmp_path / "book.xlsx"
    wb.save(path)
    return str(path)


def test_weights_are_whole_oz_or_lb_only():
    assert lh.parse_weight("12oz") == (12, "oz") and lh.parse_weight("1 lb") == (1, "lb") and lh.parse_weight(" 8 OZ ") == (8, "oz")
    assert lh.parse_weight("1.5 lb") is None and lh.parse_weight("") is None and lh.parse_weight(None) is None and lh.parse_weight("2 kg") is None


def test_sheet_rows_need_a_sku_and_a_price(tmp_path):
    path = _book(tmp_path, [("CBF-110", "12oz", 165), ("CBF-237", None, 4), ("CBF-X", "1 oz", None), ("", "1 oz", 5), ("CBF-Y", "1 oz", "n/a")])
    assert lh.read_sheet(path) == [{"sku": "CBF-110", "price": 165.0, "weight": (12, "oz")}, {"sku": "CBF-237", "price": 4.0, "weight": None}]


def test_a_workbook_without_the_sheet_is_refused(tmp_path):
    wb = openpyxl.Workbook()
    wb.save(tmp_path / "x.xlsx")
    with pytest.raises(ValueError):
        lh.read_sheet(str(tmp_path / "x.xlsx"))


def test_plan_fills_blanks_keeps_values_and_reports_missing():
    sheet = [{"sku": "CBF-110", "price": 165.0, "weight": (12, "oz")}, {"sku": "CBF-232", "price": 47.0, "weight": (1, "lb")},
             {"sku": "CBF-104", "price": 29.0, "weight": None}, {"sku": "CBF-514", "price": 3.0, "weight": None}]
    parts = {"cbf-110": {"id": 1, "price": None, "weight": None}, "CBF-232": {"id": 2, "price": 50.0, "weight": 2},
             "CBF-514": {"id": 3, "price": 3.0, "weight": None}}
    out = lh.plan(sheet, parts)
    assert out["set"] == [{"id": 1, "sku": "CBF-110", "price": 165.0, "weight": 12, "uom": "oz"}]
    assert out["kept"] == [("CBF-232", 50.0, 47.0)] and out["missing"] == ["CBF-104"]


@pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")
def test_apply_writes_only_blank_values_on_a_copy_and_is_repeatable(tmp_path):
    copy = tmp_path / "scratch.accdb"
    shutil.copy2(SCRATCH, copy)
    conn = lh._connect(str(copy))
    try:
        parts = lh.read_parts(conn)
        blank = next(k for k, v in parts.items() if not v["price"] and not v["weight"])
        priced = next((k for k, v in parts.items() if v["price"]), None)
        sheet = [{"sku": blank, "price": 12.5, "weight": (3, "oz")}] + ([{"sku": priced, "price": 999.0, "weight": None}] if priced else [])
        first = lh.plan(sheet, parts)
        assert [c["sku"] for c in first["set"]] == [blank]
        lh.apply(conn, first["set"])
        after = lh.read_parts(conn)
        assert float(after[blank]["price"]) == 12.5 and after[blank]["weight"] == 3
        if priced:
            assert after[priced]["price"] == parts[priced]["price"]            # never overwritten
        assert lh.plan(sheet, after)["set"] == []                              # a second run changes nothing
    finally:
        conn.close()


def test_the_command_line_is_a_dry_run_by_default(tmp_path, monkeypatch, capsys):
    path = _book(tmp_path, [("CBF-110", "12oz", 165)])
    calls = []

    class Conn:
        def cursor(self):
            return self

        def execute(self, *a):
            calls.append(a)

        def fetchall(self):
            return [(1, "CBF-110", None, None)]

        def commit(self):
            calls.append("commit")

        def close(self):
            pass
    monkeypatch.setattr(lh, "_connect", lambda db: Conn())
    assert lh.main(["--db", "x.accdb", "--xlsx", path]) == 0
    out = capsys.readouterr().out
    assert "CBF-110: SalesPrice 165.00, Weight 12 oz" in out and "Dry run" in out
    assert not any(isinstance(c, tuple) and c[0].startswith("UPDATE") for c in calls) and "commit" not in calls
