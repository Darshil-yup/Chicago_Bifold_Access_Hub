# access-hub/test_invoice_packages.py
"""Crates and packages: the freight class and NMFC number come out as the client's workbook works them out."""
import pytest

import invoice_access as ia
import invoice_packages as pk
import invoice_rules as rules


@pytest.fixture()
def be(monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: (_ for _ in ()).throw(RuntimeError("no mirror")))
    return ia.MemoryBackend()


def test_density_class_and_nmfc_follow_the_workbook_tables():
    glass = pk.work_out("Glass", 96, 48, 12, 500)                 # 500 lb in 32 cu ft = 15.6 -> 16
    assert glass["density"] == 16 and glass["freight_class"] == "70" and glass["rounded_class"] == "77.5" and glass["sub"] == "15"
    assert glass["nmfc"] == "86700-15 FLAT GLASS CRATED" and glass["length_over_96"] is False and glass["special_service"] == "Over Length"
    long = pk.work_out("Glass", 120, 48, 12, 400)                 # over 96 inches: the other glass column, and a special service
    assert long["length_over_96"] is True and long["special_service"] == "Over Length" and long["nmfc"].startswith("86700-")
    assert pk.work_out("Panel", 84, 40, 8, 300)["nmfc"] == "34265-" + pk.work_out("Panel", 84, 40, 8, 300)["sub"] + " ALUMINUM DOORS NOI CRATED"
    assert pk.work_out("Framing", 100, 10, 10, 90)["nmfc"].startswith("13120-")
    assert pk.work_out("Framing", 160, 10, 10, 90)["special_service"] == "Extreme Length"
    hw = pk.work_out("Hardware", 20, 10, 10, 30)
    assert hw["nmfc"] is None and hw["freight_class"] == hw["rounded_class"]
    assert pk.work_out("Glass", 10, 10, 10, 10000)["freight_class"] == "50"       # beyond the table: the densest class


def test_a_package_needs_its_size_and_weight():
    with pytest.raises(rules.InvoiceError) as e:
        pk.save_package(7, {"package_type": "Glass", "length": 96}, backend=ia.MemoryBackend())
    assert {"width", "height", "weight"} <= set(e.value.fields)
    with pytest.raises(rules.InvoiceError):
        pk.clean({"package_type": "Crate"})
    with pytest.raises(rules.InvoiceError):
        pk.clean({"length": "abc"})


def test_packages_are_numbered_per_job_changed_and_deleted(be):
    a = pk.save_package(7, {"package_type": "glass", "length": 96, "width": 48, "height": 12, "weight": 500}, backend=be)
    b = pk.save_package(7, {"package_type": "Hardware", "length": 20, "width": 10, "height": 10, "weight": 30}, backend=be)
    other = pk.save_package(8, {"package_type": "Panel", "length": 84, "width": 40, "height": 8, "weight": 300}, backend=be)
    assert (a["number"], b["number"], other["number"]) == (1, 2, 1) and a["package_type"] == "Glass"
    assert [p["id"] for p in pk.list_packages(7, backend=be)] == [a["id"], b["id"]]
    changed = pk.save_package(7, {"weight": 900}, a["id"], backend=be)
    assert changed["weight"] == 900 and changed["density"] > a["density"] and changed["number"] == 1
    pk.delete_package(7, b["id"], backend=be)
    assert [p["id"] for p in pk.list_packages(7, backend=be)] == [a["id"]]
    with pytest.raises(ia.NotFound):
        pk.delete_package(7, b["id"], backend=be)
    with pytest.raises(ia.NotFound):
        pk.delete_package(8, a["id"], backend=be)           # a package of another job


def test_the_package_routes_work_and_report_errors(monkeypatch, be):
    from fastapi.testclient import TestClient
    import dashboard_auth
    import invoice_routes
    from main import app
    monkeypatch.setattr(ia, "_backend", be)
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    try:
        c = TestClient(app)
        r = c.post("/api/dashboard/invoices/jobs/7/packages", json={"values": {"package_type": "Glass", "length": 96, "width": 48, "height": 12, "weight": 500}})
        assert r.status_code == 200 and r.json()["package"]["nmfc"] == "86700-15 FLAT GLASS CRATED" and len(r.json()["items"]) == 1
        bad = c.post("/api/dashboard/invoices/jobs/7/packages", json={"values": {"package_type": "Glass"}})
        assert bad.status_code == 422 and "length" in bad.json()["detail"]["fields"]
        pid = r.json()["package"]["id"]
        assert c.put(f"/api/dashboard/invoices/jobs/7/packages/{pid}", json={"values": {"weight": 100}}).json()["package"]["weight"] == 100
        assert c.delete(f"/api/dashboard/invoices/jobs/7/packages/{pid}").json()["items"] == []
        assert c.delete(f"/api/dashboard/invoices/jobs/7/packages/{pid}").status_code == 404
    finally:
        app.dependency_overrides.clear()
