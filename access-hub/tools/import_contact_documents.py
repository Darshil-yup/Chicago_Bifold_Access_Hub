"""
Register contact documents that are already on disk.

The Hub lists a contact's documents from T_ContactDocAttachments, not from the folder. Files that were put into
a contact's folder by hand (or by another tool) therefore do not show on the contact card until they have a row.
This script adds the missing rows. It never moves, renames, copies or deletes a file.

  python import_contact_documents.py --db "Z:\\Database\\DBMS_be.accdb"                 (dry run: lists what it would add)
  python import_contact_documents.py --db "Z:\\Database\\DBMS_be.accdb" --apply         (writes; backs the database up first)

Options: --base FOLDER   contact documents folder (default: the 'Contact Doc Attachements' row of T_Directory)
         --added-by NAME recorded in the AddedBy column (default: 'import')
         --no-backup     skip the database copy that --apply makes first

Rules: a contact's folder is <base>\\<Contact Type>\\<Company>\\<ID>-<First Middle Last> (or the older <base>\\<ID>); only files directly in it are read; the folder name must start with a number that exists in T_Contacts; the file
type must be one the Hub allows; the full path must fit the 255-character column; a file that already has a row (same path,
ignoring case) is left alone, so running it again adds nothing. Needs T_ContactDocAttachments (the Database Changes tool makes it).
Exit code 0 on success, 1 when it could not run, 2 when some items were skipped.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))          # the delivery folder keeps contact_documents.py beside this file
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # in the repository it is one folder up
import contact_documents as cd  # noqa: E402

TABLE = "T_ContactDocAttachments"


def _connect(db: str):
    import pyodbc
    return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={db};")


_ID = re.compile(r"^(\d+)(?:-.*)?$")          # "123" or "123-First Middle Last"


def _dirs(p: Path) -> list:
    return sorted((x for x in p.iterdir() if x.is_dir()), key=lambda x: x.name)


def _contact_folders(base: Path, skipped: list):
    r"""Yield (contact id, folder): <base>\<ID>\ (the first layout) or <base>\<Contact Type>\<Company>\<ID>-<First Middle Last>\ (the client's)."""
    for d1 in _dirs(base):
        m = _ID.match(d1.name)
        if m:
            yield int(m.group(1)), d1
            continue
        companies = _dirs(d1)
        if not companies:
            skipped.append((str(d1), "folder name is not a contact number"))
        for d2 in companies:
            for d3 in _dirs(d2):
                m = _ID.match(d3.name)
                if m:
                    yield int(m.group(1)), d3
                else:
                    skipped.append((str(d3), "folder name does not start with a contact number"))


def scan(base: Path, contact_ids: set, registered: set) -> dict:
    """Classify every file one level below a contact folder (see _contact_folders). Pure: touches nothing."""
    out = {"add": [], "already": 0, "skipped": []}
    if not base.is_dir():
        return out
    for cid, folder in _contact_folders(base, out["skipped"]):
        if cid not in contact_ids:
            out["skipped"].append((str(folder), f"no contact with ID {cid}"))
            continue
        for f in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
            if f.is_dir():
                out["skipped"].append((str(f), "sub-folder (only one level is read)"))
            elif os.path.normcase(str(f)) in registered:
                out["already"] += 1
            elif not cd.is_allowed(f.name):
                out["skipped"].append((str(f), f"file type .{cd.extension_of(f.name) or '?'} is not allowed"))
            elif len(str(f)) > cd.MAX_PATH or len(f.name) > 255:
                out["skipped"].append((str(f), f"path is longer than {cd.MAX_PATH} characters"))
            else:
                out["add"].append((cid, f.name, str(f), dt.datetime.fromtimestamp(f.stat().st_mtime).replace(microsecond=0)))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--base")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--added-by", default="import")
    ap.add_argument("--no-backup", action="store_true")
    a = ap.parse_args(argv)

    if not Path(a.db).is_file():
        print(f"Database not found: {a.db}")
        return 1
    try:
        conn = _connect(a.db)
    except Exception as e:  # noqa: BLE001
        print(f"Cannot open the database: {e}")
        return 1
    try:
        cur = conn.cursor()
        if not any(True for _ in cur.tables(table=TABLE, tableType="TABLE")):
            print(f"{TABLE} does not exist. Run the Database Changes tool first.")
            return 1
        base = Path(a.base) if a.base else None
        if base is None:
            row = cur.execute("SELECT [Path] FROM T_Directory WHERE Purpose = ?", (cd.DIRECTORY_PURPOSE,)).fetchone()
            base = Path((row[0] or "").strip()) if row and (row[0] or "").strip() else Path(cd.FALLBACK_BASE)
        if not base.is_dir():
            print(f"Documents folder not found: {base}")
            return 1
        contact_ids = {int(r[0]) for r in cur.execute("SELECT ID FROM T_Contacts").fetchall()}
        registered = {os.path.normcase((r[0] or "").strip()) for r in cur.execute(f"SELECT FilePath FROM {TABLE}").fetchall()}
        plan = scan(base, contact_ids, registered)

        print(f"Folder: {base}")
        print(f"Already registered: {plan['already']}   To add: {len(plan['add'])}   Skipped: {len(plan['skipped'])}")
        for cid, name, _path, _when in plan["add"]:
            print(f"  + contact {cid}: {name}")
        for where, why in plan["skipped"]:
            print(f"  ! skipped {where}: {why}")

        code = 2 if plan["skipped"] else 0
        if not a.apply:
            print("Dry run: nothing was written. Add --apply to write these rows.")
            return code
        if not plan["add"]:
            print("Nothing to add.")
            return code
        if not a.no_backup:
            conn.close()
            src = Path(a.db)
            backup = src.with_name(f"{src.stem}.backup-{dt.datetime.now():%Y%m%d-%H%M%S}-docimport{src.suffix}")
            shutil.copy2(src, backup)
            print(f"Backup: {backup}")
            conn = _connect(a.db)
            cur = conn.cursor()
        for cid, name, path, when in plan["add"]:
            cur.execute(f"INSERT INTO {TABLE} (Contact_ID, FileName, FilePath, DateAdded, AddedBy) VALUES (?, ?, ?, ?, ?)",
                        (cid, name, path, when, a.added_by))
        conn.commit()
        n = cur.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0]
        print(f"Added {len(plan['add'])} row(s). {TABLE} now has {n}.")
        return code
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
