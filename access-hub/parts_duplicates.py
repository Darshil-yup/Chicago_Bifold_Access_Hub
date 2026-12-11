# access-hub/parts_duplicates.py
"""
Duplicate parts: two or more rows of T_Parts that carry the same CBF part number (ignoring case and spaces at either end).
The ORIGINAL of a group is its oldest row (lowest ID); every other row is a duplicate. "Switching" a duplicate points everything that
used it (purchase document lines, MTO lines, inventory counts) at the original instead, in one transaction; the duplicate row itself is
left in the parts list (no longer used, so it can then be deleted or discontinued like any unused part).
Invoice lines hold free text, not a part ID, so there is nothing to switch on invoices; the answer says so.
Grouping works on plain rows so the page's count bubble can use the Hub's copy; the switch itself always checks and writes in Access.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Optional

from parts_access import REFERENCE_COLUMNS

AREAS = {"T_PurchaseDocDetails": "purchase lines", "T_MTODocDetails": "MTO lines", "T_InventoryLog": "inventory counts"}


class SwitchError(Exception):
    """The switch was refused (not a duplicate pair any more, unknown part, ...). `message` is shown as is."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def norm(cbf: Any) -> str:
    return str(cbf or "").strip().upper()


def group_rows(rows: Iterable[dict]) -> list[dict]:
    """[{cbf, original, duplicates}] for every part number used by more than one row; rows need `id` and `cbf_part_no`."""
    seen: dict[str, list[dict]] = {}
    for r in rows:
        key = norm(r.get("cbf_part_no"))
        if key and r.get("id") is not None:
            seen.setdefault(key, []).append(r)
    out = []
    for key, rs in seen.items():
        if len(rs) > 1:
            rs = sorted(rs, key=lambda r: int(r["id"]))
            out.append({"cbf": key, "original": rs[0], "duplicates": rs[1:]})
    out.sort(key=lambda g: g["cbf"])
    return out


def count(rows: Iterable[dict]) -> int:
    """How many duplicate entries there are (the originals are not counted)."""
    return sum(len(g["duplicates"]) for g in group_rows(rows))


def _connect():
    from access_bridge_test import get_connection
    return get_connection()


def usage(conn, ids: Iterable[int]) -> dict[int, dict[str, int]]:
    """{part id: {table: rows that use it}} for the given IDs, read live from Access."""
    want = {int(i) for i in ids}
    out: dict[int, dict[str, int]] = {i: {} for i in want}
    cur = conn.cursor()
    for table, col in REFERENCE_COLUMNS:
        for pid, n in cur.execute(f"SELECT [{col}], COUNT(*) FROM {table} WHERE [{col}] IS NOT NULL GROUP BY [{col}]").fetchall():
            if int(pid) in want:
                out[int(pid)][table] = int(n)
    return out


def _numbers(cur, a: int, b: int) -> dict[int, str]:
    return {int(r[0]): norm(r[1]) for r in cur.execute("SELECT [ID], [CBFPartNumber] FROM T_Parts WHERE [ID] IN (?, ?)", (a, b)).fetchall()}


def _move(cur, dup: int, original: int) -> dict[str, int]:
    moved = {}
    for table, col in REFERENCE_COLUMNS:
        cur.execute(f"UPDATE {table} SET [{col}] = ? WHERE [{col}] = ?", (original, dup))
        moved[table] = max(int(cur.rowcount or 0), 0)
    return moved


def switch(duplicate_id: int, original_id: int, *, factory: Optional[Callable] = None) -> dict:
    """Move every use of one duplicate onto its original. Refuses unless both rows exist, differ and share the part number."""
    dup, original = int(duplicate_id), int(original_id)
    if dup == original:
        raise SwitchError("A part cannot be switched to itself.")
    conn = (factory or _connect)()
    try:
        conn.autocommit = False                 # a rollback needs a real transaction; the driver only allows this before the first query
        cur = conn.cursor()
        nums = _numbers(cur, dup, original)
        if dup not in nums or original not in nums:
            raise SwitchError("One of the two parts no longer exists. Reload the list.")
        if not nums[dup] or nums[dup] != nums[original]:
            raise SwitchError("These two parts do not have the same part number, so they are not duplicates.")
        try:
            moved = _move(cur, dup, original)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {"duplicate_id": dup, "original_id": original, "moved": moved, "total": sum(moved.values())}
    finally:
        conn.close()


def switch_all(*, factory: Optional[Callable] = None) -> dict:
    """Switch every duplicate in T_Parts onto the oldest row with its part number (read live from Access, not from the Hub's copy)."""
    conn = (factory or _connect)()
    try:
        conn.autocommit = False
        cur = conn.cursor()
        groups = group_rows({"id": r[0], "cbf_part_no": r[1]} for r in cur.execute("SELECT [ID], [CBFPartNumber] FROM T_Parts").fetchall())
        totals = {t: 0 for t, _c in REFERENCE_COLUMNS}
        switched = 0
        try:
            for g in groups:
                for d in g["duplicates"]:
                    for table, n in _move(cur, int(d["id"]), int(g["original"]["id"])).items():
                        totals[table] += n
                    switched += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {"switched": switched, "moved": totals, "total": sum(totals.values())}
    finally:
        conn.close()


def documents(conn, pid: int, limit: int = 50) -> dict:
    """Where one part is used, so the page can link to each document: purchase documents, MTO documents and inventory count dates (newest first).
    No prices here. Each list is cut to `limit`; its `total` says how many there are."""
    from mto_routes import _jobs
    pid, cur = int(pid), conn.cursor()

    def day(v):
        return v.date().isoformat() if hasattr(v, "date") else (str(v)[:10] if v else "")
    buy = [{"doc_id": r[0], "doc_code": r[1] or "", "doc_type": r[2] or "", "doc_no": r[3] or "", "date": day(r[4]), "status": r[5] or "", "qty": float(r[6] or 0)}
           for r in cur.execute("SELECT h.[ID], t.[DocTypShortCode], t.[DocType], h.[Doc_No], h.[Created_Date], h.[DocStatus], SUM(d.[Qty]) "
                                "FROM (T_PurchaseDocDetails AS d INNER JOIN T_PurchasingDocs AS h ON h.[ID] = d.[PurchDoc_ID]) "
                                "INNER JOIN T_PurchaseDocType AS t ON t.[ID] = h.[DocType_ID] WHERE d.[Part_ID] = ? "
                                "GROUP BY h.[ID], t.[DocTypShortCode], t.[DocType], h.[Doc_No], h.[Created_Date], h.[DocStatus] "
                                "ORDER BY h.[Created_Date] DESC, h.[ID] DESC", (pid,)).fetchall()]
    jobs = _jobs(cur)
    mto = [{"doc_id": r[0], "job": jobs.get(int(r[1]) if r[1] is not None else -1, {}).get("job", ""), "date": day(r[2]), "status": r[3] or "Open",
            "requested": int(r[4] or 0), "pulled": int(r[5] or 0)}
           for r in cur.execute("SELECT m.[ID], m.[Project_ID], m.[Request_Date], m.[Doc_Status], SUM(d.[Requested_Qty]), SUM(d.[Pulled_Qty]) "
                                "FROM T_MTODocDetails AS d INNER JOIN T_MTODocs AS m ON m.[ID] = d.[MTODoc_ID] WHERE d.[Part_ID] = ? "
                                "GROUP BY m.[ID], m.[Project_ID], m.[Request_Date], m.[Doc_Status] ORDER BY m.[ID] DESC", (pid,)).fetchall()]
    counts = [{"date": day(r[0]), "qty": int(r[1] or 0), "lines": int(r[2] or 0)}
              for r in cur.execute("SELECT [Inventory_Date], SUM([Quantity]), COUNT(*) FROM T_InventoryLog WHERE [Part_ID] = ? "
                                   "GROUP BY [Inventory_Date] ORDER BY [Inventory_Date] DESC", (pid,)).fetchall()]
    cut = lambda rows: {"total": len(rows), "items": rows[:limit]}      # noqa: E731
    return {"purchasing": cut(buy), "mto": cut(mto), "inventory": cut(counts)}
