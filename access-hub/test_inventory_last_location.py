"""The phone app fills a picked part's location from where it was last counted."""
from datetime import datetime

from fastapi.testclient import TestClient

import inventory_routes
from main import app

client = TestClient(app)


class _Cursor:
    def __init__(self, rows):
        self.rows, self.sql, self.params = rows, None, None

    def execute(self, sql, params=()):
        self.sql, self.params = sql, params

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class _Conn:
    def __init__(self, rows):
        self.cur = _Cursor(rows)
        self.closed = False

    def cursor(self):
        return self.cur

    def close(self):
        self.closed = True


def _use(monkeypatch, rows):
    conn = _Conn(rows)
    monkeypatch.setattr(inventory_routes, "get_connection", lambda: conn)
    return conn


def test_returns_the_location_of_the_newest_count_of_the_part(monkeypatch):
    conn = _use(monkeypatch, [("B", 2, "C", datetime(2026, 10, 20))])
    r = client.get("/api/inventory/last-location", params={"part": " HG-101 "})
    assert r.status_code == 200, r.text
    assert r.json() == {"found": True, "rack": "B", "level": "2", "bin": "C", "date": "20/10/2026"}
    assert conn.cur.params == ("HG-101",) and conn.closed                          # the part is trimmed and passed as a parameter
    assert "ORDER BY il.Inventory_Date DESC, il.ID DESC" in conn.cur.sql and "TOP 1" in conn.cur.sql


def test_a_part_never_counted_has_no_location(monkeypatch):
    _use(monkeypatch, [])
    assert client.get("/api/inventory/last-location", params={"part": "NEW-1"}).json() == {"found": False}


def test_a_part_is_required(monkeypatch):
    _use(monkeypatch, [])
    assert client.get("/api/inventory/last-location").status_code == 422
    assert client.get("/api/inventory/last-location", params={"part": ""}).status_code == 422


def test_the_route_does_not_shadow_the_other_inventory_routes(monkeypatch):
    _use(monkeypatch, [(datetime(2026, 10, 20),)])
    r = client.get("/api/inventory/dates")                                           # still its own route, not read as a part
    assert r.status_code == 200 and r.json() == ["20/10/2026"]
