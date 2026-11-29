"""
Load the hardware sale prices from the workbook's 'Hardware Price' sheet into T_Parts.

The Hub's Hardware Price List is built from Access (T_Parts), and today the hardware parts have no SalesPrice there. This reads the sheet
(Invoice_Temp NEW.xlsx, from row 4: column B SKU, H weight such as '12oz' or '1 lb', J sale price) and fills, for every SKU that exists in T_Parts:

  SalesPrice            only when it is empty or 0
  Weight and WeightUOM  only when Weight is empty or 0 and the sheet's weight is a whole number of oz or lb

Nothing that already has a value is overwritten, a SKU that is not in T_Parts is only reported, and running it again changes nothing.

  python load_hardware_prices.py --db "Z:\\Database\\DBMS_be.accdb" --xlsx "Invoice_Temp NEW.xlsx"            (dry run: lists what it would set)
  python load_hardware_prices.py --db "Z:\\Database\\DBMS_be.accdb" --xlsx "Invoice_Temp NEW.xlsx" --apply    (writes; backs the database up first)

Options: --no-backup   skip the database copy that --apply makes first
Exit code 0 on success, 1 when it could not run.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import sys
from pathlib import Path

SHEET = "Hardware Price"
FIRST_ROW = 4
_WEIGHT = re.compile(r"^\s*(\d+)\s*(oz|lb)s?\s*$", re.IGNORECASE)


def _connect(db: str):
    import pyodbc
    return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={db};")


def parse_weight(text):
    """('12', 'oz') -> (12, 'oz'); anything that is not a whole number of oz or lb -> None."""
    m = _WEIGHT.match(str(text or ""))
    return (int(m.group(1)), m.group(2).lower()) if m else None


def read_sheet(path: str) -> list:
    """[{sku, price, weight}] for every row of the sheet that has a SKU and a numeric price. Pure: only reads the file."""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    if SHEET not in wb.sheetnames:
        raise ValueError(f"the workbook has no sheet named '{SHEET}'")
    out = []
    for row in wb[SHEET].iter_rows(min_row=FIRST_ROW, values_only=True):
        sku, weight, price = (str(row[1] or "").strip(), row[7] if len(row) > 7 else None, row[9] if len(row) > 9 else None)
        if not sku or sku.lower() in ("package options",):
            continue
        try:
            value = round(float(price), 2)
        except (TypeError, ValueError):
            continue
        if value > 0:
            out.append({"sku": sku, "price": value, "weight": parse_weight(weight)})
    return out


def plan(sheet: list, parts: dict) -> dict:
    """What would change. `parts` maps a CBF part number (any case) to {id, price, weight}. Pure."""
    index = {k.strip().lower(): v for k, v in parts.items()}
    out = {"set": [], "kept": [], "missing": []}
    for item in sheet:
        part = index.get(item["sku"].lower())
        if part is None:
            out["missing"].append(item["sku"])
            continue
        change = {"id": part["id"], "sku": item["sku"]}
        if not part.get("price"):
            change["price"] = item["price"]
        elif abs(float(part["price"]) - item["price"]) > 0.004:
            out["kept"].append((item["sku"], float(part["price"]), item["price"]))
        if item["weight"] and not part.get("weight"):
            change["weight"], change["uom"] = item["weight"]
        if len(change) > 2:
            out["set"].append(change)
    return out


def read_parts(conn) -> dict:
    cur = conn.cursor()
    cur.execute("SELECT [ID], [CBFPartNumber], [SalesPrice], [Weight] FROM T_Parts WHERE [CBFPartNumber] IS NOT NULL")
    return {str(r[1]).strip(): {"id": r[0], "price": r[2], "weight": r[3]} for r in cur.fetchall()}


def apply(conn, changes: list) -> None:
    cur = conn.cursor()
    for c in changes:
        if "price" in c:
            cur.execute("UPDATE T_Parts SET [SalesPrice] = ? WHERE [ID] = ? AND ([SalesPrice] IS NULL OR [SalesPrice] = 0)", (c["price"], c["id"]))
        if "weight" in c:
            cur.execute("UPDATE T_Parts SET [Weight] = ?, [WeightUOM] = ? WHERE [ID] = ? AND ([Weight] IS NULL OR [Weight] = 0)",
                        (c["weight"], c["uom"], c["id"]))
    conn.commit()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--db", required=True, help="the Access back-end file")
    ap.add_argument("--xlsx", required=True, help="the workbook with the Hardware Price sheet")
    ap.add_argument("--apply", action="store_true", help="write the changes (default is a dry run)")
    ap.add_argument("--no-backup", action="store_true", help="skip the database copy that --apply makes first")
    args = ap.parse_args(argv)
    try:
        sheet = read_sheet(args.xlsx)
        conn = _connect(args.db)
    except Exception as e:  # noqa: BLE001 - a clear message, not a traceback, for whoever runs this
        print(f"Could not start: {e}")
        return 1
    try:
        result = plan(sheet, read_parts(conn))
        print(f"{len(sheet)} priced row(s) on the sheet; {len(result['set'])} part(s) to fill in; {len(result['missing'])} not in T_Parts.")
        for c in result["set"]:
            bits = ([f"SalesPrice {c['price']:.2f}"] if "price" in c else []) + ([f"Weight {c['weight']} {c['uom']}"] if "weight" in c else [])
            print(f"  {c['sku']}: " + ", ".join(bits))
        for sku in result["missing"]:
            print(f"  not found in T_Parts: {sku}")
        for sku, have, sheet_price in result["kept"]:
            print(f"  kept {sku}: Access has {have:.2f}, the sheet says {sheet_price:.2f}")
        if not args.apply:
            print("\nDry run - nothing was changed. Re-run with --apply to write.")
            return 0
        if result["set"]:
            if not args.no_backup:
                backup = Path(args.db).with_name(f"{Path(args.db).stem}.before-hardware-prices-{dt.datetime.now():%Y%m%d-%H%M%S}{Path(args.db).suffix}")
                shutil.copy2(args.db, backup)
                print(f"Backup: {backup}")
            apply(conn, result["set"])
            print(f"Updated {len(result['set'])} part(s).")
        else:
            print("Nothing to change.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
