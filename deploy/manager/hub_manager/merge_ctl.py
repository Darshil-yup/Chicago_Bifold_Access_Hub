"""Merge screen: run the existing merge engine, capture its report, and turn it into tables, the unlinked-worker list and employee-map.csv."""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Callable, Optional

# Matches the lines format_report() prints: two spaces, the table name, then five right-aligned counts.
_ROW = re.compile(r"^\s{2}(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")
_FROM = re.compile(r"^From (.+)$")
_UNLINKED = re.compile(r"not copied: (.+?) is not linked to a person in Access \((\d+) (lines|punches)\)")


def parse_rows(text: str) -> list[dict]:
    rows, source = [], ""
    for line in text.splitlines():
        m = _FROM.match(line)
        if m:
            source = m.group(1).strip()
            continue
        m = _ROW.match(line)
        if m and not m.group(1).startswith("table"):
            rows.append({"source": source, "table": m.group(1), "read": int(m.group(2)), "copied": int(m.group(3)),
                         "existing": int(m.group(4)), "conflicts": int(m.group(5)), "skipped": int(m.group(6))})
    return rows


def parse_unlinked(text: str) -> list[dict]:
    """Workers the engine could not link, once each: the lines and punches it reported added together, and which kinds were seen."""
    best: dict[str, int] = {}
    kinds: dict[str, list[str]] = {}
    for name, n, kind in _UNLINKED.findall(text):
        best[name] = best.get(name, 0) + int(n)
        if kind not in kinds.setdefault(name, []):
            kinds[name].append(kind)
    return [{"name": k, "count": v, "kind": "+".join(kinds[k])} for k, v in best.items()]


def _map_path(folder: Path) -> Path:
    return Path(folder) / "incoming" / "employee-map.csv"


def read_map(folder: Path) -> dict[str, int]:
    p = _map_path(folder)
    out: dict[str, int] = {}
    if p.is_file():
        for row in csv.reader(p.read_text(encoding="utf-8-sig").splitlines()):
            if len(row) >= 2 and row[0].strip() and row[1].strip().isdigit():
                out[row[0].strip().lower()] = int(row[1])
    return out


def set_mapping(folder: Path, name: str, contact_id) -> None:
    """Add or replace one line of incoming/employee-map.csv (the file the engine reads to link a name to a contact).
    Header, comment and other rows stay as they were, with their own capitalisation."""
    name = (name or "").strip()
    if not name:
        raise ValueError("A worker name is needed.")
    try:
        cid = int(contact_id)
    except (TypeError, ValueError):
        raise ValueError("Choose a contact.") from None
    if cid <= 0:
        raise ValueError("Choose a contact.")
    p = _map_path(folder)
    rows = list(csv.reader(p.read_text(encoding="utf-8-sig").splitlines())) if p.is_file() else []
    done = False
    for row in rows:
        if len(row) >= 2 and row[0].strip().lower() == name.lower() and row[1].strip().isdigit():
            row[1] = str(cid)
            done = True
    if not done:
        rows.append([name, str(cid)])
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows(rows)


def employee_contacts(main: str) -> list[dict]:
    """Employee contacts of the main database, read-only, for the picker."""
    import pyodbc
    conn = pyodbc.connect(rf"Driver={{Microsoft Access Driver (*.mdb, *.accdb)}};Dbq={main};ReadOnly=1;")
    try:
        cur = conn.cursor()
        cur.execute("SELECT ID, [First Name], [Last Name], Active FROM T_Contacts WHERE [Contact Type] LIKE 'Employee%' ORDER BY [First Name], [Last Name]")
        return [{"id": r[0], "name": " ".join(x for x in (r[1], r[2]) if x), "active": bool(r[3])} for r in cur.fetchall()]
    finally:
        conn.close()


def run_engine(fn: Callable, folder: Path, **kw) -> dict:
    """Call a merge-engine function with its printing captured. Returns {"code", "text"}; a SystemExit message becomes text with code 1.
    Callers must never forward a `force` option to the engine: nothing here may override its safety stops."""
    import inspect
    lines: list[str] = []
    out = lambda *a: lines.append(" ".join(str(x) for x in a))      # noqa: E731
    extra = {"ask": (lambda *_: "")} if "ask" in inspect.signature(fn).parameters else {}      # run_check takes no ask
    try:
        code = fn(Path(folder), out=out, **extra, **kw)
    except SystemExit as e:
        if e.code in (None, 0):
            code = 0
        elif isinstance(e.code, int):
            code = e.code                      # an exit status, not a message: keep it and add no text
        else:
            lines.append(str(e.code))
            code = 1
    return {"code": int(code or 0), "text": "\n".join(lines)}


def main_info(folder: Path, main: Optional[str] = None) -> dict:
    """The main database the engine would use, its size, and whether the Hub or Access is using it."""
    import merge_databases as md
    try:
        path = md.read_destination(Path(folder) / "destination", main)
        return {"ok": True, "path": str(path), "mb": round(path.stat().st_size / 1e6), "open_in_access": md.open_by_another(path), "hub_running": md.hub_using(path)}
    except SystemExit as e:
        return {"ok": False, "message": str(e.code)}
    except OSError as e:
        return {"ok": False, "message": f"The main database could not be read: {e}"}
