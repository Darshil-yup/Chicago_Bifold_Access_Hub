# Parts module (v1): design

Date: 2026-11-21. Status: design approved by the owner in chat; spec awaiting review.
Source material: the Access front end (`DBMS.accdb` forms, queries, `PartPricing` module, read from a copy), the back end `DBMS_be.accdb` (read-only), the client's job workbooks (`docs/product/NEXT-MODULES-PARTS-INVOICE-PURCHASING.md`).

## 1. Goal

Give the owner a **Parts** page on the Hub dashboard that does what the Access Part List, Part Details and Part Price List forms do today: find parts quickly, open a part card, add and edit parts, discontinue them, manage their documents, see their picture, and see the price list. Access stays the record; nothing is stored only in the Hub.

**v1 scope (owner's choice):** part list + part card, and the price list.
**Not in v1:** vendor catalog browse (`T_PartsVendor`, 9,471 rows) and "add to my parts"; the bulk "update list prices from purchase documents" macro; image upload; the part picker used on purchase documents (belongs to the Purchasing module); the inventory link; the door configurator and hardware catalog for quotes (Invoice module).

## 2. What Access has today (verified)

| Item | Finding |
|---|---|
| `T_Parts` | 1,848 rows. 1,777 not discontinued, 71 discontinued (`Discontinued` is the text `Yes`/`No`). 3 rows have no CBF part number; 14 part numbers occur twice. Only 98 have a list purchase price, 21 an effective price, 5 a sales price. |
| Lookup columns | `PartType_ID`, `Vendor_ID`, `Manufacturer_ID`, `PriceUOM_ID` are Short Text(4) that hold a **4-byte little-endian integer** (the ODBC driver returns `'\x02\x00\x00\x00'` for 2). `Finish_ID` is a normal integer. A scratch-copy test proved that ODBC `INSERT` and `UPDATE` of these columns with plain integers works and the joins to `T_PartType` and `T_Contacts` still hold. |
| Vendors | Contacts with `Contact Type = 'Vendor'` (`Q_Vendor_List`). The Hub's Contacts mirror already has them. |
| Finishes | `Tbl_Metal_Finish` (76 rows) is **linked from `Z:\Database\DnM DB.accdb`**, not from the back end. The back end's `MetalFinishes` (46 rows) matches it by id but 28 finishes that parts use are missing from it. The owner chose: read DnM DB read-only. |
| Part types | `T_PartType`: Crate, Extrusion, Glass, Hardware, Hinge, Office Supplies, Screen, Tools, Miscellaneous, Msc-Charges, Product. |
| Documents | `T_PartDocAttachments` (CBFPartNumber, FileName, FilePath), files under `<T_Directory 'Part Doc Attachements'>\<CBFPartNumber>\`; 87 rows. The Hub config already has `PART_DOC_BASE_DIR` (`Z:\Database\Documnts\Part`). |
| Picture | `T_Parts.PartPicture` is an Access attachment field; ODBC returns the file name. The Hub already resolves and serves part pictures (`mirror/images.py`, `GET /api/parts/{cbf}/image`). |
| Forms | `F_Part_List` (filters: type, vendor, CBF no, vendor part no, finish, description, wild search; hides discontinued), `F_Part_Details` (Details tab + Picture tab), `F_Part_Details_Quick`, `F_Part_Price_List`, `F_Part_ListVendor`, `F_Part_Search(_DS/_OLD)`. |

### Business rules found in the Access code (to reproduce)

1. **Required to save:** part type, vendor, CBF part number.
2. **Audit:** on insert `DateCreated`, `DateModified`, `CreatedBy`, `ModifiedBy`; on save `DateModified`, `ModifiedBy`. (Access writes the Windows user; the Hub writes `Hub (owner)`, as Contacts does.)
3. **New CBF part number by type** (`Cmd_NewPartNum`): next = (highest number already used with that prefix and range, else the start) + 1, where the number is the part after the 4-character prefix.

| Part type | Prefix and range | Start |
|---|---|---|
| Hardware | `CBF-11??` | 1100 |
| Extrusion (vendor Tubelite, Inc) | `<vendor part no>-<finish code>`, needs both | |
| Extrusion (other vendors) | `EXT-2???` | 2000 |
| Glass | `GLS-3???` | 3500 |
| Hinge | `CGH-4???` | 4500 |
| Crate | `CRT-91??` | 9100 |
| Screen | `SCR-92??` | 9200 |
| Tools | `CBF-93??` | 9300 |
| Miscellaneous | `CBF-95??` | 9500 |
| Office Supplies | `CBF-97??` | 9700 |
| Msc-Charges | `CBF-98??` | 9800 |
| Product and any other | `CBF-99??` | 9950 |

   Checked on the data: 781 of 793 Tubelite extrusions follow `<vendor part no>-<finish code>`. Many older numbers do not follow the type prefixes (for example Hardware `CBF-12xx`); the generator is for **new** numbers only and never rejects an existing one.
4. **Purchase price on the price list:** `1.2 × MAX(ROUND(Unit_Price))` over lines of **vendor invoices** (`DocType_ID = 7`) created in the last 730 days; if there is none, `EffectivePurchasePrice`. The sales price column is `SalesPrice`.
5. **Documents:** added by copying the file into the part's folder and inserting a row; deleting removes the row and the file; opening uses the stored path.
6. Discontinued parts are hidden from the list by default.

## 3. Architecture

Same shape as the Contacts module: **Access is the record; the Hub keeps a refreshed SQLite copy for fast search; every edit is written straight to Access and read back.** (Rejected: live Access reads per request, which are slow and fight Access locking; extending the phone-app `parts` table, which is keyed by part number and cannot hold duplicates or blanks.)

| Unit | Purpose | Depends on |
|---|---|---|
| `access-hub/parts_rules.py` | Field list, validation, number generator, lookup decoder, price rule. Pure, no I/O. | nothing |
| `access-hub/parts_access.py` | The Access gateway for parts: read all, read one, insert, update, discontinue, hard delete with reference check, documents rows, finish list from DnM DB. A real backend and an in-memory fake for tests. | `parts_rules`, pyodbc |
| `access-hub/part_documents.py` | Folder resolution and path safety for part documents, reusing `contact_documents` helpers (name cleaning, allowed types, size limit, `inside()` path check). | `contact_documents` |
| `access-hub/mirror/store.py` (+) | New tables `part_cards` and `finishes`; list/search/count/filter functions; upsert and delete with the same keep-newer, grace and tombstone rules the contacts table has. The phone app's `parts` table and `GET /api/parts` are not touched. | existing store |
| `access-hub/mirror/refresh.py` (+) | `refresh_part_cards()` (one `T_Parts` read plus one grouped purchase-price read) and `refresh_finishes()` (DnM DB, read-only), added to the existing refresh cycle. | gateway |
| `access-hub/part_routes.py` | REST under `/api/dashboard/parts`, behind `dashboard_auth.require_dashboard` (owner). | gateway, store |
| `access-hub/templates/dashboard.html` (+), `_hubnav.html` (+) | The Parts page: list, filters, card dialog, price-list view, export menu. | routes |
| `deploy/installer/module-src/resources/...` | Packaged copies equal to the sources (an existing test enforces it). | |

### Configuration
`DNM_DB_PATH` (new, default: `DnM DB.accdb` in the same folder as the back end). `PART_DOC_BASE_DIR` and `PART_IMAGE_BASE_DIR` already exist; the documents folder is read from `T_Directory` (row 'Part Doc Attachements') with the config value as fallback, as for contacts.

## 4. Data model

### Mirror table `part_cards` (key: Access `T_Parts.ID`)
`id`, `cbf_part_no`, `vendor_part_no`, `manufacturer_part_no`, `part_type_id`, `part_type`, `vendor_id`, `vendor`, `manufacturer_id`, `manufacturer`, `finish_id`, `finish`, `part_description`, `purpose`, `list_purchase_price`, `effective_purchase_price`, `sales_price`, `purchase_price` (the rule in 2.4), `price_uom_id`, `price_uom`, `price_section`, `finish_multiplier`, `finish_setup_cost`, `makeup`, `thermal_performance`, `thickness`, `width`, `breadth`, `length`, `weight`, `weight_uom`, `standard_warranty`, `extended_warranty`, `extended_warranty_cost`, `lead_time_days`, `reorder_level`, `target_level`, `quantity_per_unit`, `minimum_order_quantity`, `notes`, `website`, `part_picture`, `discontinued` (0/1), `date_created`, `date_modified`, `created_by`, `modified_by`, a lowercase `search_text`, `duplicate_flag`, `has_image`, `updated_at`. Not mirrored: `Application_ID`, `Documents` (Access attachment/legacy).

`finishes`: `id`, `code`, `color`, `description`, `multiplier`, `warranty`, `std_warranty`, `extended_warranty`, `tubelite_setup_cost` (from `Tbl_Metal_Finish`).

### Lookup decoding
`decode_lookup(raw)`: `None`/empty gives `None`; otherwise the first 4 characters encoded with cp1252 (latin-1 fallback) read as a little-endian integer. Writes pass plain integers (proven by the scratch test).

## 5. API (`/api/dashboard/parts`, owner login)

| Method and path | Does |
|---|---|
| `GET /` | List: `q` (wild), `part_type`, `vendor_id`, `cbf`, `vendor_part`, `finish_id`, `description`, `discontinued` (`no` default, `yes`, `all`), `sort`, `page`, `page_size`. Returns items, total, and counts per part type. |
| `GET /{id}` | One part with `documents_count`, `has_image`, `warnings` (for example `duplicate_part_number`). |
| `POST /` | Create. 422 with field messages; 409 `duplicate_part_number` unless `confirm_duplicate`. |
| `PATCH /{id}` | Update; only the fields sent. Renaming a part number re-checks duplicates and moves its documents rows. |
| `POST /{id}/discontinue`, `POST /{id}/restore` | Soft delete and undo (`Discontinued` = `Yes`/`No`). |
| `DELETE /{id}` | Guarded hard delete: 409 `referenced` listing where it is used (`T_PurchaseDocDetails`, `T_MTODocDetails`, `T_InventoryLog`, documents) or when the check cannot run (fail safe). |
| `GET /next-number?part_type_id=&vendor_id=&vendor_part=&finish_id=` | Generated number per 2.3. |
| `GET /lookups` | Part types, vendors (Contacts of type Vendor), finishes, units of measure. |
| `GET /{id}/documents`, `POST`, `GET .../{doc_id}/download`, `DELETE .../{doc_id}` | Part documents, same limits and path safety as contact documents. |
| `GET /{id}/image` | The existing picture resolver (view only). |
| `GET /price-list` and `GET /price-list/export?format=csv\|xlsx\|pdf` | The price list: part type, vendor, CBF part no, vendor part no, finish, description, purchase price, sales price; same filters as the list; export through `export_formats`. |

## 6. Validation and write path

- **Save requires** part type, vendor and CBF part number (422 otherwise). Numeric fields must be numbers (prices and sizes not negative). Text lengths follow the Access field sizes. `Discontinued` is `Yes` or `No`.
- **Insert/update** use the same ODBC route Contacts uses: one writer connection, parameterised SQL, read back the row, upsert the mirror. Lookup ids are written as integers. Attachment columns (`PartPicture`, `Documents`) are never named in a write.
- **Mirror rules** (as contacts): keep-newer on refresh, 60 s grace for a row just created, 60 s tombstone after a delete, so Access's read cache cannot resurrect or hide a change.
- **Duplicates:** an existing duplicate is shown with a flag and can be edited; creating or renaming into a duplicate needs `confirm_duplicate`.
- **DnM DB** is opened `ReadOnly=1`; if it is missing or busy the last cached finishes are used and the page shows a notice.

## 7. UI

A **Parts** entry in the dashboard left menu (owner), beside Contacts, built from the same components (toolbar, table, card dialog, Export menu, mobile rules).
- **List:** search box (wild), filters for part type, vendor and finish, a "Show discontinued" switch, counts per type, sortable columns (CBF part no, type, vendor, vendor part no, finish, description), paging. Opens the card on click. **Add part** button.
- **Card:** header (CBF part no, type chip, discontinued chip); sections Details (type, vendor, finish, numbers, description, purpose, website), Pricing (list, effective, sales, unit, section, finish multiplier and setup cost, warranties, make-up), Size and stock (dimensions, weight, lead time, reorder, target, minimum order, quantity per unit), Notes, Documents (drop zone, list, view, download, delete), Picture (view only), footer with created/changed by. Buttons: Edit, Discontinue/Restore, Delete permanently. "Generate" next to the part number.
- **Price list tab:** the table in 5 with the Export menu.

## 8. Testing

- Unit: `parts_rules` (decoder round trip including bytes 0x80 to 0x9f, number generator for every type and the Tubelite rule, price rule, validation), documents path safety.
- Mirror: store functions, refresh with a fake connection, keep-newer, grace and tombstone behaviour, `/api/parts` for the phone app unchanged.
- Routes: every endpoint against the in-memory fake gateway, including 401 without login, 409 duplicate, referenced delete, fail-safe delete.
- Scratch integration: against a copy of the back end only (never `Z:`): insert, update, discontinue, hard delete guard, lookup columns, then the mirror refresh.
- Browser check on the scratch Hub (port 8193, `.claude/dev-hub-contacts.bat`), desktop and 375 px.
- Resource sync test and the release preflight before the module is built.

## 9. Risks and open items

| Risk | Handling |
|---|---|
| ACE read cache hides a fresh commit | Same keep-newer, grace and tombstone rules as Contacts. |
| Lookup bytes above 0x7f decode wrongly | Decoder tested over 0..255; cp1252 with latin-1 fallback. |
| `DnM DB.accdb` missing at a client | Cached finishes; clear notice; no write ever. Confirm with the client that the file is at `Z:\Database`. |
| Existing duplicate or blank part numbers | Flagged, never blocked; blank rows show as "(no number)". |
| Purchase-price query on a big table | One grouped query per refresh; measured in the scratch test; cached in the mirror. |
| The 1.2 factor and 730-day window are Access rules | Reproduced as constants in `parts_rules`; confirm with the client they still hold. |

Questions for the client: is `DnM DB.accdb` the finish list to keep using; is the 1.2 purchase-price factor still right; should discontinued parts stay hidden by default.

## 10. Delivery

One module release (next after 1.6.25) built with the usual recipe; **no database change** for the client; the documents folder and `DnM DB.accdb` must be reachable from the Hub PC. Docs updated: API reference, config reference, CHANGELOG, release notes, roadmap R-38.
