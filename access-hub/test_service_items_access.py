"""Service items the worker list offers but Access lacks are added to Access, and weeks parked on them are requeued."""
import sqlite3

import service_items_access as sia


class FakeCursor:
    def __init__(self, conn):
        self.conn, self._rows = conn, []

    def execute(self, sql, params=()):
        if sql.startswith("SELECT"):
            self._rows = [(n,) for n, _ in self.conn.items]
        else:
            self.conn.items.append(tuple(params))
        return self

    def fetchall(self):
        return self._rows


class FakeAccess:
    def __init__(self, items):
        self.items, self.commits, self.closed = [(n, "FAB") for n in items], 0, False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed = True


def _hub(items):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE service_items (type TEXT, item TEXT, position INT)")
    c.executemany("INSERT INTO service_items VALUES (?,?,0)", items)
    return c


def _queue():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE pending_transactions (id INTEGER PRIMARY KEY, transaction_type TEXT, status TEXT, attempts INT, last_error TEXT)")
    c.executemany("INSERT INTO pending_transactions (transaction_type,status,attempts,last_error) VALUES (?,?,?,?)", [
        ("timesheet", "needs_review", 3, "line 1: service item 'Training' is not in the Access timesheet list"),
        ("timesheet", "needs_review", 3, "line 1: job 'X' is not in the Access job list"),
        ("timesheet", "pending", 0, None),
    ])
    return c


def setup_function(_):
    sia._recent.clear()


def test_missing_item_is_added_with_the_access_type_and_stuck_weeks_requeued():
    access = FakeAccess(["Cutting", "Assembly"])
    q = _queue()
    out = sia.sync(access_conn=access, hub_conn=_hub([("FAB", "Cutting"), ("OVHD", "Training"), ("PTO", "Retreat")]), queue_conn=q, aliases={})
    assert out["added"] == ["Training", "Retreat"]
    assert ("Training", "OHD") in access.items and ("Retreat", "TOF") in access.items
    assert out["requeued"] == 1
    st = dict(q.execute("SELECT id, status FROM pending_transactions").fetchall())
    assert st[1] == "pending" and st[2] == "needs_review"          # only the service-item week moved


def test_nothing_to_add_changes_nothing():
    access = FakeAccess(["Cutting", "training"])                 # name match ignores case
    q = _queue()
    out = sia.sync(access_conn=access, hub_conn=_hub([("FAB", "Cutting"), ("OVHD", "Training")]), queue_conn=q, aliases={})
    assert out == {"added": [], "requeued": 0} and access.commits == 0
    assert q.execute("SELECT COUNT(*) FROM pending_transactions WHERE status='needs_review'").fetchone()[0] == 2


def test_an_alias_that_resolves_is_not_duplicated():
    access = FakeAccess(["Paid Time"])
    out = sia.sync(access_conn=access, hub_conn=_hub([("PTO", "P.T.O.")]), queue_conn=_queue(), aliases={"p.t.o.": "Paid Time"})
    assert out["added"] == []


def test_a_dangling_alias_does_not_hide_a_missing_item():
    access = FakeAccess(["Cutting"])
    out = sia.sync(access_conn=access, hub_conn=_hub([("PTO", "P.T.O.")]), queue_conn=_queue(), aliases={"p.t.o.": "Paid Time"})
    assert out["added"] == ["P.T.O."]


def test_empty_answer_from_access_writes_nothing():
    access = FakeAccess([])
    assert sia.sync(access_conn=access, hub_conn=_hub([("OVHD", "Training")]), queue_conn=_queue(), aliases={}) is None
    assert access.items == []


def test_access_trouble_is_not_fatal():
    class Broken(FakeAccess):
        def cursor(self):
            raise RuntimeError("locked")
    assert sia.sync(access_conn=Broken([]), hub_conn=_hub([("OVHD", "Training")]), queue_conn=_queue(), aliases={}) is None


def test_second_run_right_after_does_not_add_it_twice():
    access = FakeAccess(["Cutting"])
    hub = _hub([("OVHD", "Training")])
    sia.sync(access_conn=access, hub_conn=hub, queue_conn=_queue(), aliases={})
    access.items = [(n, t) for n, t in access.items if n != "Training"]     # Access still shows the older list
    out = sia.sync(access_conn=access, hub_conn=hub, queue_conn=_queue(), aliases={})
    assert out["added"] == []


def test_without_write_through_nothing_is_attempted(monkeypatch):
    import config
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", False)
    assert sia.sync() is None
