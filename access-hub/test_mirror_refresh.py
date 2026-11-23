"""
Tests for mirror.refresh — an in-memory SQLite DB stands in for MS Access,
with the same table/column names the *_SQL strings use, so the remap + lookup
+ load logic runs without the Access driver.
"""
import sqlite3

import pytest

from mirror import refresh
from mirror.store import MirrorStore


class FakeAccess:
    """Minimal pyodbc-connection-shaped wrapper around sqlite3 seeded to match schema."""

    def __init__(self):
        c = sqlite3.connect(":memory:")
        c.executescript(
            """
            CREATE TABLE T_PartType (ID INT, Part_Type TEXT);
            INSERT INTO T_PartType VALUES (4,'Hardware'),(2,'Extrusion');

            CREATE TABLE MetalFinishes (MetalFinishID INT, ShortCode TEXT, Description TEXT);
            INSERT INTO MetalFinishes VALUES (2,'C2','C2 - CLASS II CLEAR'),
                                             (4,'DB','DB - CLASS I DARK BRONZE');

            CREATE TABLE "T_Contacts" (
                ID INT, Company TEXT, "Contact Type" TEXT, "First Name" TEXT, "Last Name" TEXT,
                "E-mail Address" TEXT, "Business Phone" TEXT, "Mobile Phone-1" TEXT,
                "Address-1" TEXT, "Address-2" TEXT, City TEXT, State TEXT, ZIP TEXT
            );
            INSERT INTO "T_Contacts" VALUES
              (93,'ART CNC Machining LLC','Vendor',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL),
              (153,'Tubelite, Inc','Vendor',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL),
              (500,'Acme Corp','Customer','John','Doe','john@acme.com','555-0100',NULL,'123 Main St',NULL,'Chicago','IL','60601'),
              (600,'Job Site Alpha','Job-Location',NULL,NULL,NULL,NULL,NULL,'456 Site Ave',NULL,'Chicago','IL','60602');

            CREATE TABLE T_Parts (
                CBFPartNumber TEXT, PartType_ID INT, Finish_ID INT, Vendor_ID INT,
                VendorPartNumber TEXT, PartDescription TEXT, Discontinued TEXT, PartPicture TEXT
            );
            INSERT INTO T_Parts VALUES
              ('CBF-101GL-DB', 4, 4, 93, 'CBF-101', 'Bottom Guide Bracket - Left', 'No', 'CBF-101GL-DB.jpg'),
              ('CBF-000',      4, NULL, NULL, '', 'Misc Hardware', 'Yes', ''),
              ('E0056-C2',     2, 2, 153, 'E0056', 'DOOR EXT.', 'No', '');

            CREATE TABLE T_ProjectStatus (ID INT, Status TEXT);
            INSERT INTO T_ProjectStatus VALUES (7,'Relased for Fabrication'),(20,'Shipped');

            CREATE TABLE T_InquiryStatus (ID INT, Inquiry_Status TEXT);
            INSERT INTO T_InquiryStatus VALUES (4,'Quote Progressing'),(5,'Quote Submitted');

            CREATE TABLE T_InquirySource (ID INT, Source TEXT);
            INSERT INTO T_InquirySource VALUES (1,'Chicago BiFold Web'),(4,'Email to Brian');

            CREATE TABLE T_CustomerRole (ID INT, Role TEXT);
            INSERT INTO T_CustomerRole VALUES (3,'General Contractor'),(4,'Glazing Contractor');

            CREATE TABLE T_ProjectType (ID INT, Project_Type TEXT);
            INSERT INTO T_ProjectType VALUES (1,'Restaurant/Bar'),(3,'Commercial (Other)');

            CREATE TABLE T_Inquiry (
                Inquiry_ID INT, Inquiry_Number TEXT, Customer_ID INT, Project_ID INT,
                Shipping_Address_Same INT, Shipping_ID INT, Source TEXT, Inquiry_Date TEXT,
                Contact_Persons_Role TEXT, Project_Type TEXT, Project_Info TEXT, Project_Details TEXT,
                Inquiry_Status INT, Recorded_By TEXT, DateCreated TEXT, DateModified TEXT
            );
            INSERT INTO T_Inquiry VALUES
              (1,'2024-0820-03',500,600,0,NULL,'4','2024-08-20','4','3','Acme Tower','Clear anodized',5,'Brian',NULL,NULL),
              (2,'2024-0718-01',500,NULL,0,NULL,'1','2024-07-18','3','1',NULL,NULL,4,'Ryan',NULL,NULL),
              (3,'2019-0219-4',999,NULL,0,NULL,NULL,'2019-02-19',NULL,NULL,'Old Job',NULL,5,'Sunil',NULL,NULL);

            CREATE TABLE T_ProjectManagement (ID INT, Inquiry_ID INT, Project_Status INT);
            INSERT INTO T_ProjectManagement VALUES (10,1,7),(11,2,20),(12,3,NULL);
            """
        )
        c.commit()
        self.conn = c
        self.closed = False

    def cursor(self):
        return self.conn.cursor()

    def close(self):
        self.closed = True
        self.conn.close()


@pytest.fixture()
def store(tmp_path):
    s = MirrorStore(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    yield s
    s.close()


def test_refresh_parts_resolves_lookups_and_flags(store):
    holder = {}

    def factory():
        holder["c"] = FakeAccess()
        return holder["c"]

    n = refresh.refresh_parts(store, conn_factory=factory)
    assert n == 3
    assert holder["c"].closed is True

    p = store.get_part("CBF-101GL-DB")
    assert p["part_type"] == "Hardware"
    assert p["vendor"] == "ART CNC Machining LLC"
    assert p["finish"] == "DB"
    assert p["has_image"] == 1
    assert p["discontinued"] == 0

    disc = store.get_part("CBF-000")
    assert disc["discontinued"] == 1
    assert disc["vendor"] == ""  # NULL Vendor_ID -> empty


def test_refresh_projects_dedups_and_names(store):
    refresh.refresh_projects(store, conn_factory=lambda: FakeAccess())
    projects = {p["project_number"]: p for p in store.get_projects(open_only=False)}
    assert set(projects) == {"2024-0820-03", "2024-0718-01", "2019-0219-4"}
    # Project_Info missing -> falls back to customer company
    assert projects["2024-0718-01"]["project_name"] == "Acme Corp"


def test_refresh_projects_status_range_default(store, monkeypatch):
    import config
    monkeypatch.setattr(config, "PROJECT_OPEN_MODE", "status_range")
    monkeypatch.setattr(config, "PROJECT_ACTIVE_STATUS_MIN", 7)
    monkeypatch.setattr(config, "PROJECT_ACTIVE_STATUS_MAX", 18)
    refresh.refresh_projects(store, conn_factory=lambda: FakeAccess())
    # FakeAccess: 2024-0820-03=7 (active), 2024-0718-01=20 (shipped), 2019-0219-4=NULL
    assert {p["project_number"] for p in store.get_projects(open_only=True)} == {"2024-0820-03"}
    assert len(store.get_projects(open_only=False)) == 3


def test_refresh_projects_status_in_mode(store, monkeypatch):
    import config
    monkeypatch.setattr(config, "PROJECT_OPEN_MODE", "status_in")
    monkeypatch.setattr(config, "PROJECT_OPEN_STATUSES", {"relased for fabrication"})
    refresh.refresh_projects(store, conn_factory=lambda: FakeAccess())
    open_nums = {p["project_number"] for p in store.get_projects(open_only=True)}
    assert open_nums == {"2024-0820-03"}  # only the 'Relased for Fabrication' one


def test_refresh_parts_propagates_connection_failure(store):
    def boom():
        raise RuntimeError("Access unreachable")

    with pytest.raises(RuntimeError):
        refresh.refresh_parts(store, conn_factory=boom)


def test_refresh_all_isolates_and_records(store):
    def boom():
        raise RuntimeError("Access unreachable")

    # monkeypatch both halves' default factory path by patching the module fn
    import mirror.refresh as mr
    orig = mr._default_conn_factory
    mr._default_conn_factory = boom
    try:
        result = refresh.refresh_all(store)
    finally:
        mr._default_conn_factory = orig

    assert result["parts"] is None and result["projects"] is None and result["inquiries"] is None
    assert result["jobs"] is None
    assert {e["stage"] for e in result["errors"]} == {"parts", "part_cards", "purchasing", "invoices", "projects", "inquiries", "jobs", "board", "contacts"}
    assert store.get_meta("last_refresh_result") is not None


def test_has_image_uses_flat_folder_scan(store, tmp_path, monkeypatch):
    import config
    imgdir = tmp_path / "Part Images"
    imgdir.mkdir()
    (imgdir / "CBF-101GL-DB.jpg").write_bytes(b"x")   # has an image file
    (imgdir / "E0056-C2.png").write_bytes(b"x")
    monkeypatch.setattr(config, "PART_IMAGE_BASE_DIR", str(imgdir))

    refresh.refresh_parts(store, conn_factory=lambda: FakeAccess())
    assert store.get_part("CBF-101GL-DB")["has_image"] == 1   # file present
    assert store.get_part("E0056-C2")["has_image"] == 1       # file present (png)
    assert store.get_part("CBF-000")["has_image"] == 0        # no file, no PartPicture


def test_has_image_falls_back_to_vendor_part_number(store, tmp_path, monkeypatch):
    """Some real client images are filed under the vendor part number, not the CBF one."""
    import config
    imgdir = tmp_path / "Part Images"
    imgdir.mkdir()
    (imgdir / "E0056.jpg").write_bytes(b"x")  # FakeAccess: E0056-C2's VendorPartNumber
    monkeypatch.setattr(config, "PART_IMAGE_BASE_DIR", str(imgdir))

    refresh.refresh_parts(store, conn_factory=lambda: FakeAccess())
    assert store.get_part("E0056-C2")["has_image"] == 1
    # CBF-000 has no PartPicture and no file under its CBF number or vendor number
    assert store.get_part("CBF-000")["has_image"] == 0


def test_has_image_falls_back_to_partpicture_when_folder_missing(store, monkeypatch):
    import config
    monkeypatch.setattr(config, "PART_IMAGE_BASE_DIR", "Z:\\nope\\does-not-exist")
    refresh.refresh_parts(store, conn_factory=lambda: FakeAccess())
    # FakeAccess seeds PartPicture='CBF-101GL-DB.jpg' for that row, empty for others
    assert store.get_part("CBF-101GL-DB")["has_image"] == 1
    assert store.get_part("CBF-000")["has_image"] == 0


def test_coerce_fk_handles_le_bytes_str():
    assert refresh._coerce_fk("\x04\x00\x00\x00") == 4
    assert refresh._coerce_fk("]\x00\x00\x00") == 93
    assert refresh._coerce_fk(7) == 7
    assert refresh._coerce_fk("") is None
    assert refresh._coerce_fk(None) is None


def test_refresh_inquiries_resolves_lookups_and_contacts(store):
    holder = {}

    def factory():
        holder["c"] = FakeAccess()
        return holder["c"]

    n = refresh.refresh_inquiries(store, conn_factory=factory)
    assert n == 3
    assert holder["c"].closed is True

    # 1st inquiry: 2024-0820-03
    inq1 = store.get_inquiry("2024-0820-03")
    assert inq1 is not None
    assert inq1["customer_name"] == "Acme Corp"
    assert inq1["customer_email"] == "john@acme.com"
    assert inq1["customer_phone"] == "555-0100"
    assert inq1["has_customer_email"] == 1
    assert inq1["is_broken_link"] == 0
    assert inq1["job_site_name"] == "Job Site Alpha"
    assert "456 Site Ave" in inq1["job_site_address"]
    assert inq1["status_name"] == "Quote Submitted"
    assert inq1["source_name"] == "Email to Brian"
    assert inq1["role_name"] == "Glazing Contractor"
    assert inq1["project_type_name"] == "Commercial (Other)"

    # 3rd inquiry: broken link (customer_id 999)
    inq3 = store.get_inquiry("2019-0219-4")
    assert inq3 is not None
    assert inq3["is_broken_link"] == 1
    assert inq3["customer_email"] == ""
    assert inq3["has_customer_email"] == 0


def test_refresh_all_includes_inquiries(store):
    res = refresh.refresh_all(store)
    assert res["parts"] is not None
    assert res["projects"] is not None
    assert res["inquiries"] is not None
    assert res["errors"] == []
    meta = store.get_meta("last_refresh_result")
    assert meta["inquiries"] == res["inquiries"]

