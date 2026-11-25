# access-hub/test_hardware_sheet.py
import datetime
import io

import pypdf
import pytest
from fastapi.testclient import TestClient

import hardware_sheet as hs
import parts_access as pa
import part_routes
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/parts"
CARDS = [
    {"cbf_part_no": "CBF-232", "part_type": "Hardware", "manufacturer_part_no": "BF01-6501", "finish": "Stainless Steel", "part_description": "Twinbolt Lock Mechanism",
     "notes": "Interlock\nTwin Bolt Lock", "weight": 1, "weight_uom": "lb", "length": 11, "width": 1, "breadth": 1, "sales_price": 47, "discontinued": 0},
    {"cbf_part_no": "CBF-110", "part_type": "Hardware", "finish": "Mill", "part_description": "Top hung bifold trolley", "sales_price": 165, "discontinued": 0},
    {"cbf_part_no": "CBF-1288-S", "part_type": "hardware", "part_description": "Shoot bolt rod", "sales_price": 72.5, "discontinued": 0},
    {"cbf_part_no": "CBF-99", "part_type": "Hardware", "part_description": "no price yet", "sales_price": None, "discontinued": 0},
    {"cbf_part_no": "CBF-98", "part_type": "Hardware", "part_description": "zero price", "sales_price": 0, "discontinued": 0},
    {"cbf_part_no": "CBF-97", "part_type": "Hardware", "part_description": "retired", "sales_price": 5, "discontinued": 1},
    {"cbf_part_no": "EXT-2001", "part_type": "Extrusion", "part_description": "not hardware", "sales_price": 9, "discontinued": 0},
]


def test_only_active_hardware_with_a_price_is_listed_in_sku_order():
    rows = hs.sheet_rows(CARDS)
    assert [r["sku"] for r in rows] == ["CBF-110", "CBF-232", "CBF-1288-S"]       # natural order: 110 < 232 < 1288
    assert [r["n"] for r in rows] == [1, 2, 3]


def test_row_fields_follow_the_workbooks_style():
    r = hs.sheet_rows(CARDS)[1]
    assert r["mfr_part_no"] == "BF01-6501" and r["color"] == "Stainless Steel" and r["name"] == "Twinbolt Lock Mechanism"
    assert "description" not in r and r["weight"] == "1 lb" and r["dimension"] == "11 inch x 1 inch x 1 inch" and r["price"] == 47.0
    bare = hs.sheet_rows(CARDS)[0]
    assert bare["weight"] == "" and bare["dimension"] == "" and bare["mfr_part_no"] == ""


def test_the_pdf_is_landscape_lists_the_columns_and_the_prices():
    data = hs.build_pdf(hs.sheet_rows(CARDS), {}, today=datetime.date(2026, 11, 25))
    reader = pypdf.PdfReader(io.BytesIO(data))
    text = " ".join(reader.pages[0].extract_text().split())
    assert reader.pages[0].mediabox.width > reader.pages[0].mediabox.height
    for s in ("HARDWARE PRICE LIST", "11-25-2026", "SKU (PART NUMBER)", "CBF-232", "Twinbolt Lock Mechanism", "$165.00", "$72.50", "$47.00"):
        assert s in text, s
    assert "CBF-99" not in text and "EXT-2001" not in text
    assert "Interlock" not in text and "DESCRIPTION" not in text       # Notes are internal and never printed


def test_a_long_list_repeats_the_heading_on_every_page():
    many = [{"cbf_part_no": f"CBF-{i}", "part_type": "Hardware", "part_description": "x", "sales_price": 1, "discontinued": 0} for i in range(200, 330)]
    pages = pypdf.PdfReader(io.BytesIO(hs.build_pdf(hs.sheet_rows(many)))).pages
    assert len(pages) > 1 and all("SALE PRICE" in " ".join(pg.extract_text().split()) for pg in pages)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    pa.set_backend(pa.MemoryBackend())
    monkeypatch.setattr(part_routes, "mirror_store", lambda: store)
    store.set_meta("part_lookups", {"types": [{"id": 4, "name": "Hardware"}, {"id": 2, "name": "Extrusion"}], "vendors": [{"id": 93, "name": "Acme"}],
                                    "uoms": [{"id": 3, "name": "EA"}]})
    yield store
    pa.set_backend(None)


def _add(**kw):
    values = {"part_type_id": 4, "vendor_id": 93, "part_description": "x"}
    values.update(kw)
    return client.post(BASE, json={"values": values})


def test_route_says_so_when_no_hardware_part_has_a_price_yet(env):
    assert _add(cbf_part_no="CBF-1101").status_code == 200
    r = client.get(f"{BASE}/hardware-price-sheet")
    assert r.status_code == 404 and "sales price" in str(r.json())


def test_route_returns_the_pdf_csv_and_xlsx_of_the_same_rows(env):
    assert _add(cbf_part_no="CBF-1101", sales_price=29, part_description="Lever handle").status_code == 200
    assert _add(cbf_part_no="CBF-1102", part_description="No price").status_code == 200
    pdf = client.get(f"{BASE}/hardware-price-sheet")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF" and pdf.headers["content-type"] == "application/pdf"
    csv = client.get(f"{BASE}/hardware-price-sheet?format=csv")
    assert csv.status_code == 200 and "CBF-1101" in csv.text and "Lever handle" in csv.text and "CBF-1102" not in csv.text
    first, second = csv.text.splitlines()[:2]
    assert first.endswith("Name,Weight,Dimension,Sale price") and second.endswith("Lever handle,,,29.0")      # every value under its own heading
    assert client.get(f"{BASE}/hardware-price-sheet?format=xlsx").content[:2] == b"PK"
    assert client.get(f"{BASE}/hardware-price-sheet?format=doc").status_code == 400
