"""
introspect_access.py  --  Read-only schema dump of the MS Access company DB.

WHY THIS EXISTS
---------------
The Access-gateway refactor (serving the parts list + part images from Access,
and driving all sync from the hub) needs the EXACT table names, column names,
column types and key definitions of the live database.  This script produces
that, read-only, and writes it to `access_schema.json` so it can be shared.

It never writes to the database.  It only runs SELECT / catalog queries.

USAGE
-----
    cd access-hub
    #   ACCESS_DB_PATH must point at the .accdb (set in .env or the environment),
    #   OR pass --db-path explicitly. Point it at a COPY, not the live Z:\ file.
    python tools/introspect_access.py                                    # all tables
    python tools/introspect_access.py --db-path "Z:\Database\DBMS_be.accdb"
    python tools/introspect_access.py --tables T_Parts T_PartDocAttachments
    python tools/introspect_access.py --samples 3                        # + N sample rows/table

Windows PowerShell note: run `cd access-hub` on its own line; `&&` is not
supported in Windows PowerShell 5.1.

OUTPUT
------
    - console report
    - access_schema.json   (structured, safe to send back for the refactor)

Binary / OLE / image columns are reported by type and never dumped as bytes;
sample values for them show "<BINARY n bytes>".
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

_HUB_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _HUB_DIR.parent
sys.path.insert(0, str(_HUB_DIR))


def _bootstrap_env(cli_db_path: str | None) -> str | None:
    """
    Resolve ACCESS_DB_PATH before importing access_bridge_test (which reads it
    on import). Priority: --db-path > existing env var > .env in access-hub/
    > .env at repo root.
    """
    if cli_db_path:
        os.environ["ACCESS_DB_PATH"] = cli_db_path

    if not os.getenv("ACCESS_DB_PATH"):
        try:
            from dotenv import load_dotenv
            for candidate in (_HUB_DIR / ".env", _REPO_ROOT / ".env"):
                if candidate.exists():
                    load_dotenv(candidate)
                    if os.getenv("ACCESS_DB_PATH"):
                        break
        except ImportError:
            pass

    return os.getenv("ACCESS_DB_PATH")

# Tables the application currently touches -- introspected first / flagged.
KNOWN_APP_TABLES = [
    "T_Parts",
    "T_AppUsers",
    "T_ProjectManagement",
    "T_Inquiry",
    "T_StorageLocation",
    "T_MTODocs",
    "T_MTODocDetails",
    "T_PurchasingDocs",
    "T_PurchaseDocDetails",
    "T_InventoryLog",
]

# ODBC SQL type code -> readable name (best effort; Access/ACE subset).
SQL_TYPE_NAMES = {
    -7: "BIT", -6: "TINYINT", -5: "BIGINT", -4: "LONGVARBINARY(OLE/Image)",
    -3: "VARBINARY", -2: "BINARY", -1: "LONGVARCHAR(Memo)",
    1: "CHAR", 2: "NUMERIC", 3: "DECIMAL", 4: "INTEGER", 5: "SMALLINT",
    6: "FLOAT", 7: "REAL", 8: "DOUBLE", 9: "DATETIME(9)", 12: "VARCHAR",
    91: "DATE", 92: "TIME", 93: "TIMESTAMP", 11: "TIMESTAMP",
}
BINARY_TYPE_CODES = {-4, -3, -2}


def type_name(code) -> str:
    try:
        return SQL_TYPE_NAMES.get(int(code), f"SQL_TYPE_{code}")
    except (TypeError, ValueError):
        return str(code)


def jsonable(value):
    """Make a cell value safe for JSON / console without dumping binary blobs."""
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<BINARY {len(bytes(value))} bytes>"
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def list_user_tables(cursor) -> list[str]:
    names = []
    for row in cursor.tables(tableType="TABLE"):
        name = row.table_name
        if name and not name.startswith(("MSys", "USys", "~", "f_")):
            names.append(name)
    return sorted(names)


def describe_columns(cursor, table: str) -> list[dict]:
    cols: list[dict] = []
    try:
        for c in cursor.columns(table=table):
            cols.append({
                "name": c.column_name,
                "type_code": c.data_type,
                "type": type_name(c.data_type),
                "size": c.column_size,
                "nullable": bool(c.nullable) if c.nullable is not None else None,
                "is_binary_like": int(c.data_type) in BINARY_TYPE_CODES
                if c.data_type is not None else False,
            })
    except Exception as exc:  # pragma: no cover - driver dependent
        # Some Access catalog rows carry names the driver can't decode
        # (utf-16 error). Fall back to an empty result set + cursor.description.
        print(f"    [warn] cursor.columns failed for {table}: {exc} — using SELECT fallback",
              file=sys.stderr)
        try:
            cursor.execute(f"SELECT * FROM [{table}] WHERE 1=0")
            for d in cursor.description:
                cols.append({
                    "name": d[0],
                    "type_code": None,
                    "type": getattr(d[1], "__name__", str(d[1])),
                    "size": d[3],
                    "nullable": bool(d[6]) if d[6] is not None else None,
                    "is_binary_like": False,
                })
        except Exception as exc2:
            print(f"    [warn] SELECT fallback also failed for {table}: {exc2}", file=sys.stderr)
    return cols


def describe_primary_keys(cursor, table: str) -> list[str]:
    try:
        return [r.column_name for r in cursor.primaryKeys(table=table)]
    except Exception:
        return []


def describe_indexes(cursor, table: str) -> list[dict]:
    out: list[dict] = []
    try:
        for r in cursor.statistics(table=table):
            if r.index_name:
                out.append({
                    "index": r.index_name,
                    "column": r.column_name,
                    "unique": (r.non_unique == 0) if r.non_unique is not None else None,
                })
    except Exception:
        pass
    return out


def sample_rows(cursor, table: str, n: int) -> list[dict]:
    if n <= 0:
        return []
    try:
        cursor.execute(f"SELECT TOP {int(n)} * FROM [{table}]")
        headers = [d[0] for d in cursor.description]
        return [dict(zip(headers, (jsonable(v) for v in row))) for row in cursor.fetchall()]
    except Exception as exc:
        print(f"    [warn] sample read failed for {table}: {exc}", file=sys.stderr)
        return []


def row_count(cursor, table: str):
    try:
        cursor.execute(f"SELECT COUNT(*) FROM [{table}]")
        return int(cursor.fetchone()[0])
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only MS Access schema dump")
    ap.add_argument("--db-path", help="Path to the .accdb (overrides .env ACCESS_DB_PATH)")
    ap.add_argument("--tables", nargs="*", help="Only these tables (default: all user tables)")
    ap.add_argument("--samples", type=int, default=0, help="Sample N rows per table (default 0)")
    ap.add_argument("--out", default="access_schema.json", help="Output JSON path")
    args = ap.parse_args()

    db_path = _bootstrap_env(args.db_path)
    if not db_path:
        print("[ERROR] No Access DB path. Pass --db-path \"...\\file.accdb\" or set "
              "ACCESS_DB_PATH in access-hub/.env or the repo-root .env.", file=sys.stderr)
        return 2
    if not Path(db_path).exists():
        print(f"[ERROR] Access DB not found at: {db_path}", file=sys.stderr)
        return 2
    print(f"Using Access DB: {db_path}")

    from access_bridge_test import get_connection  # noqa: E402  (env must be set first)

    conn = get_connection()  # autocommit=True, read-only usage
    cursor = conn.cursor()

    all_tables = list_user_tables(cursor)
    if args.tables:
        wanted = [t for t in args.tables if t in all_tables]
        missing = [t for t in args.tables if t not in all_tables]
        for m in missing:
            print(f"[warn] requested table not found: {m}", file=sys.stderr)
    else:
        # Known app tables first, then the rest.
        wanted = [t for t in KNOWN_APP_TABLES if t in all_tables]
        wanted += [t for t in all_tables if t not in wanted]

    report = {
        "database": None,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "all_user_tables": all_tables,
        "tables": {},
    }
    try:
        report["database"] = conn.getinfo(2)  # SQL_DATABASE_NAME
    except Exception:
        pass

    print("=" * 70)
    print(f"MS ACCESS SCHEMA DUMP  ({len(wanted)} tables)")
    print("=" * 70)

    for table in wanted:
        cols = describe_columns(cursor, table)
        pks = describe_primary_keys(cursor, table)
        idx = describe_indexes(cursor, table)
        cnt = row_count(cursor, table)
        samples = sample_rows(cursor, table, args.samples)
        binary_cols = [c["name"] for c in cols if c["is_binary_like"]]

        report["tables"][table] = {
            "known_app_table": table in KNOWN_APP_TABLES,
            "row_count": cnt,
            "primary_keys": pks,
            "columns": cols,
            "indexes": idx,
            "binary_like_columns": binary_cols,
            "samples": samples,
        }

        flag = "  <-- app table" if table in KNOWN_APP_TABLES else ""
        print(f"\n### {table}{flag}   rows={cnt}")
        print(f"    PK: {', '.join(pks) or '(none detected)'}")
        for c in cols:
            marks = []
            if c["name"] in pks:
                marks.append("PK")
            if c["is_binary_like"]:
                marks.append("BINARY/IMAGE?")
            if c["nullable"] is False:
                marks.append("NOT NULL")
            suffix = f"  [{', '.join(marks)}]" if marks else ""
            print(f"      - {c['name']:<28} {c['type']:<22} size={c['size']}{suffix}")
        if binary_cols:
            print(f"    >>> possible image/OLE columns: {', '.join(binary_cols)}")

    Path(args.out).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print("\n" + "=" * 70)
    print(f"Wrote {args.out}  ({Path(args.out).stat().st_size} bytes)")
    print("Send that file back to continue the refactor.")
    print("=" * 70)

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
