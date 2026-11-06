"""
Keep the timesheet workers in step with their people in Access (T_Contacts): the sign-in PIN, whether the person is still active, and the name.

Both places hold these facts: the worker's row in the Hub (timesheet.db employees: pin, active) and the contact in Access (T_Contacts: Password,
Active), joined by employees.contact_id. Before this, a change made in one never reached the other. Now every refresh (about once a minute) makes
them agree, and the one that CHANGED wins, whichever side it was.

How it knows which side changed: the Hub remembers the value both sides had the last time they agreed (table employees_sync). A side that
differs from that memory has changed.
  * Only the Hub changed  -> the new value is written to Access (T_Contacts.Password / Active, DateModified, ModifiedBy "Hub").
  * Only Access changed   -> the Hub takes it (a new PIN is hashed for sign-in; a person made inactive can no longer sign in).
  * Both changed, differently -> Access wins (it is the record), and the clash is logged.
NAME: the Hub's name for the worker (employees.name) and the contact's First + Last name are kept EQUAL (the client asked for one name for a person in
Access, in the timesheet database and in the sign-in list). Renamed in the Hub only -> the contact's first/last name become the new name; any other
difference (renamed in Access, both renamed, or simply different the first time) -> the Hub's worker takes the contact's name and every old line,
punch and sign-off follows it (so history stays with the person). Access is the record. A worker that cannot take the name because another worker
already has it (two logins for one person) is left as it is and listed under name_clashes.
A PIN typed straight into the Hub's database (employees.pin) is also scrambled into the sign-in copy, so the worker can really sign in with it.
First time (nothing remembered yet): equal -> remembered; one side empty -> filled from the other; both set but different -> Access wins for a PIN,
and "inactive" wins for active (a person marked gone anywhere is gone everywhere).

Care taken
  * Only a 4-digit PIN is ever taken from Access's Password field. Access passwords of any other shape (the old Access forms use things like
    "FT1234") are left exactly as they are, never copied into the Hub and never overwritten until the Hub's PIN is changed on purpose.
  * A contact shared by two Hub logins (one person, two names) is left alone: there is no single PIN to agree on. It is listed in the result.
  * Nothing is deleted. A worker with no link to an Access contact is not touched.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

import config
from email_access import EmailConfigUnavailable

logger = logging.getLogger("hub.employees_access")

_UNSET = object()
_warned: set = set()                   # name clashes already logged, so the minute-by-minute sync does not repeat them


def _is_pin(v: Any) -> bool:
    return isinstance(v, str) and len(v) == 4 and v.isdigit()


class AccessBackend:
    """The real thing: pyodbc against the company database."""

    def _conn(self):
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e

    def read(self, ids: list) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            out = {}
            for r in cur.execute("SELECT ID, [Password], Active, [First Name], [Last Name] FROM T_Contacts").fetchall():
                if r[0] in ids:
                    pw = (str(r[1]).strip() if r[1] is not None else "") or None
                    out[int(r[0])] = {"password": pw, "active": bool(r[2]) if r[2] is not None else True,
                                      "first": (r[3] or "").strip(), "last": (r[4] or "").strip()}
            return out
        finally:
            conn.close()

    def write(self, contact_id: int, password: Any = _UNSET, active: Any = _UNSET, first: Any = _UNSET, last: Any = _UNSET) -> None:
        conn = self._conn()
        try:
            sets, args = [], []
            if first is not _UNSET:
                sets.append("[First Name] = ?"); args.append(first)
            if last is not _UNSET:
                sets.append("[Last Name] = ?"); args.append(last)
            if password is not _UNSET:
                sets.append("[Password] = ?"); args.append(password)
            if active is not _UNSET:
                sets.append("Active = ?"); args.append(bool(active))
            if not sets:
                return
            sets += ["DateModified = ?", "ModifiedBy = ?"]
            args += [datetime.now().replace(microsecond=0), "Hub"]
            conn.cursor().execute(f"UPDATE T_Contacts SET {', '.join(sets)} WHERE ID = ?", (*args, int(contact_id)))
            conn.commit()
        finally:
            conn.close()


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, contacts: Optional[dict] = None):
        self.contacts = {k: dict(v) for k, v in (contacts or {}).items()}
        self.down = False
        self.writes: list = []

    def read(self, ids: list) -> dict:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        return {k: dict(v) for k, v in self.contacts.items() if k in ids}

    def write(self, contact_id: int, password: Any = _UNSET, active: Any = _UNSET, first: Any = _UNSET, last: Any = _UNSET) -> None:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        c = self.contacts.setdefault(contact_id, {"password": None, "active": True, "first": "", "last": ""})
        if first is not _UNSET:
            c["first"] = first
        if last is not _UNSET:
            c["last"] = last
        if password is not _UNSET:
            c["password"] = password
        if active is not _UNSET:
            c["active"] = bool(active)
        self.writes.append((contact_id, password, active) if first is _UNSET and last is _UNSET else (contact_id, password, active, first, last))


_override = None


def set_backend(backend) -> None:
    """Tests (and nothing else) swap the Access layer."""
    global _override
    _override = backend


def get_backend():
    if _override is not None:
        return _override
    if not config.ACCESS_DB_PATH:
        return None
    return AccessBackend()


def _ensure(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS employees_sync (emp_id TEXT PRIMARY KEY, pin_seen TEXT, active_seen INTEGER)")
    have = {r["name"] for r in conn.execute("PRAGMA table_info(employees_sync)")}
    for col in ("name_seen", "access_name_seen"):
        if col not in have:
            conn.execute(f"ALTER TABLE employees_sync ADD COLUMN {col} TEXT")


def sync_cache() -> Optional[dict]:
    """Make the workers' PIN and active flag agree with Access. Returns what was done, or None when there is no Access."""
    backend = get_backend()
    if backend is None:
        return None
    from Timesheet import auth as ts_auth
    from Timesheet import db as tdb

    conn = tdb.get_connection()
    res = {"checked": 0, "pushed": 0, "pulled": 0, "conflicts": 0, "shared_contacts": [], "not_pin": 0, "renamed": 0}
    try:
        _ensure(conn)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees)")}
        has_pin = "pin" in cols
        rows = [dict(r) for r in conn.execute(
            "SELECT emp_id, name, active, pin_hash, " + ("pin" if has_pin else "NULL AS pin") + ", contact_id FROM employees WHERE contact_id IS NOT NULL")]
        by_contact: dict[int, list[dict]] = {}
        for r in rows:
            by_contact.setdefault(int(r["contact_id"]), []).append(r)
        try:
            access = backend.read(list(by_contact))
        except EmailConfigUnavailable as e:
            logger.info("workers sync skipped: %s", e)
            return None
        seen_rows = {r["emp_id"]: r for r in conn.execute("SELECT emp_id, pin_seen, active_seen, name_seen, access_name_seen FROM employees_sync")}
        with conn:
            for cid, group in by_contact.items():
                if len(group) > 1:
                    res["shared_contacts"].append({"contact_id": cid, "logins": [g["name"] for g in group]})
                    continue
                e = group[0]
                a = access.get(cid)
                if a is None:
                    continue                      # the contact is not in Access (any more): nothing to agree with
                res["checked"] += 1
                seen = seen_rows.get(e["emp_id"])
                # ── PIN ──
                hub_pin = (str(e["pin"]).strip() if e.get("pin") else None) or None
                if has_pin and hub_pin and not ts_auth.verify_secret(hub_pin, e.get("pin_hash")):
                    conn.execute("UPDATE employees SET pin_hash = ? WHERE emp_id = ?", (ts_auth.hash_secret(hub_pin), e["emp_id"]))   # the PIN was typed straight into the table
                acc_pw = a["password"]
                acc_pin = acc_pw if _is_pin(acc_pw) else None
                if acc_pw and not acc_pin:
                    res["not_pin"] += 1
                s_pin = seen["pin_seen"] if seen else _UNSET
                new_seen_pin = hub_pin
                if hub_pin != acc_pw:
                    if s_pin is _UNSET:                                   # first time we meet this person
                        if hub_pin and not acc_pw:
                            backend.write(cid, password=hub_pin); res["pushed"] += 1
                        elif acc_pin and (not hub_pin or hub_pin != acc_pin):
                            if hub_pin:
                                res["conflicts"] += 1
                            _take_pin(conn, e, acc_pin, ts_auth, has_pin); res["pulled"] += 1; new_seen_pin = acc_pin
                        # an Access password that is not a PIN (e.g. FT1234) is left alone
                    else:
                        hub_changed = hub_pin != s_pin
                        acc_changed = bool(acc_pin) and acc_pin != s_pin
                        if hub_changed and acc_changed:
                            res["conflicts"] += 1
                            _take_pin(conn, e, acc_pin, ts_auth, has_pin); res["pulled"] += 1; new_seen_pin = acc_pin
                        elif hub_changed and hub_pin:
                            backend.write(cid, password=hub_pin); res["pushed"] += 1
                        elif acc_changed:
                            _take_pin(conn, e, acc_pin, ts_auth, has_pin); res["pulled"] += 1; new_seen_pin = acc_pin
                # ── active ──
                hub_act, acc_act = bool(e["active"]), bool(a["active"])
                s_act = (None if not seen or seen["active_seen"] is None else bool(seen["active_seen"]))
                new_seen_act = hub_act
                if hub_act != acc_act:
                    if s_act is None:                                     # first time: "inactive" wins
                        winner = False
                    else:
                        hub_changed, acc_changed = hub_act != s_act, acc_act != s_act
                        winner = acc_act if (acc_changed and not hub_changed) or (acc_changed and hub_changed) else hub_act
                        if acc_changed and hub_changed:
                            res["conflicts"] += 1
                    if winner != acc_act:
                        backend.write(cid, active=winner); res["pushed"] += 1
                    if winner != hub_act:
                        conn.execute("UPDATE employees SET active = ? WHERE emp_id = ?", (1 if winner else 0, e["emp_id"])); res["pulled"] += 1
                    new_seen_act = winner
                # ── name ──
                hub_name = e["name"]
                acc_name = " ".join(x for x in (a.get("first"), a.get("last")) if x)
                s_hub = seen["name_seen"] if seen and seen["name_seen"] is not None else None
                s_acc = seen["access_name_seen"] if seen and seen["access_name_seen"] is not None else None
                new_hub_name, new_acc_name = hub_name, acc_name
                if acc_name and hub_name != acc_name:
                    known = s_hub is not None and s_acc is not None
                    hub_changed = known and hub_name != s_hub
                    acc_changed = known and acc_name != s_acc
                    if hub_changed and not acc_changed:
                        # renamed in the Hub only: the contact takes the new name
                        first, last = _split_name(hub_name, a.get("last"))
                        backend.write(cid, first=first, last=last); res["pushed"] += 1; res["renamed"] += 1
                        new_acc_name = " ".join(x for x in (first, last) if x)
                    else:
                        # first meeting, renamed in Access, or the two simply differ: the contact is the record, the Hub's worker takes its name
                        # (one name for the person in Access, the timesheet database and the sign-in list)
                        if hub_changed and acc_changed:
                            res["conflicts"] += 1
                        if rename_worker(conn, hub_name, acc_name):
                            res["renamed"] += 1; res["pulled"] += 1; new_hub_name = acc_name
                        else:
                            res.setdefault("name_clashes", []).append({"worker": hub_name, "access_name": acc_name, "contact_id": cid})
                            if (hub_name, acc_name) not in _warned:
                                _warned.add((hub_name, acc_name))
                                logger.warning("workers sync: %r cannot take the Access name %r (another worker already has it)", hub_name, acc_name)
                conn.execute("INSERT INTO employees_sync (emp_id, pin_seen, active_seen, name_seen, access_name_seen) VALUES (?,?,?,?,?) ON CONFLICT(emp_id) DO UPDATE SET "
                             "pin_seen = excluded.pin_seen, active_seen = excluded.active_seen, name_seen = excluded.name_seen, access_name_seen = excluded.access_name_seen",
                             (e["emp_id"], new_seen_pin, 1 if new_seen_act else 0, new_hub_name, new_acc_name))
    finally:
        conn.close()
    if res["pushed"] or res["pulled"] or res["conflicts"]:
        logger.info("workers sync: %s", {k: v for k, v in res.items() if k != "shared_contacts"})
    return res


def _split_name(full: str, keep_last: Optional[str]) -> tuple[str, str]:
    """"Joyce Mielcarek" -> ("Joyce", "Mielcarek"). One word only: it is the first name and the last name stays as it is in Access."""
    parts = str(full or "").split()
    if len(parts) <= 1:
        return (parts[0] if parts else ""), (keep_last or "")
    return parts[0], " ".join(parts[1:])


# every place the Hub stores a worker's name as text: (table, column)
NAME_COLUMNS = (("entries", "employee"), ("clock_events", "employee"), ("week_status", "employee"), ("week_status", "decided_by"),
                ("change_requests", "employee"), ("change_requests", "decided_by"), ("access_overrides", "employee"), ("pto_absences", "requested_by"))


def rename_worker(conn, old: str, new: str) -> bool:
    """Rename a worker and everything that carries the old name, so the history stays with the person. False when the new name is taken."""
    if not new or old == new:
        return False
    if conn.execute("SELECT 1 FROM employees WHERE name = ? COLLATE NOCASE AND name <> ?", (new, old)).fetchone():
        return False
    conn.execute("UPDATE employees SET name = ? WHERE name = ?", (new, old))
    logger.info("workers sync: %r is now %r", old, new)
    for table, col in NAME_COLUMNS:
        try:
            conn.execute(f"UPDATE {table} SET {col} = ? WHERE {col} = ?", (new, old))
        except Exception:  # noqa: BLE001 - a table this database does not have
            pass
    try:
        conn.execute("UPDATE pto_staff SET name = ? WHERE name = ?", (new, old))
    except Exception:  # noqa: BLE001
        pass
    return True


def _take_pin(conn, e: dict, pin: str, ts_auth, has_pin: bool) -> None:
    """Access has a new PIN for this person: the Hub takes it (the sign-in checks the scrambled copy)."""
    conn.execute("UPDATE employees SET pin_hash = ?" + (", pin = ?" if has_pin else "") + " WHERE emp_id = ?",
                 (ts_auth.hash_secret(pin), *((pin,) if has_pin else ()), e["emp_id"]))
