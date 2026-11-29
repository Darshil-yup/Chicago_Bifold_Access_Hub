# ADR-0016: One export engine for CSV, Excel and PDF, with CSV bytes held stable

| | |
|---|---|
| **Status** | Accepted |
| **Date** | 2026-11-19 (`464b8c1`, 1.6.25) |
| **Relates to** | [ADR-0007](0007-packaged-windows-service-installer.md) (new bundled libraries) |

## Context

Over the 1.6.x work, each list in the dashboard and in the Timesheet app grew its own "Export CSV" endpoint. The owner and the bookkeeper asked for Excel and PDF as well, and
for QuickBooks `.IIF` for timesheet lines. Twelve separate menus each doing their own formatting would drift, and some existing CSVs are consumed by other tools, so their
bytes could not change.

## Decision

`access-hub/export_formats.py` is the single engine. An endpoint builds `(title, columns, rows, meta)` once and calls `respond_export(fmt, …)`; `?format=csv|xlsx|pdf` selects the output
(**csv by default, so every existing URL and its bytes are unchanged** — guarded by golden-file tests in `access-hub/golden_exports/`).

| Format | Library | Notes |
|---|---|---|
| CSV | stdlib `csv.writer` | Byte-identical to the previous endpoints: no BOM, `\n` line endings, **no formula guard**. |
| Excel | `openpyxl` | Real numbers and dates with number formats; **text cells always stored as strings, never formulas**; frozen, filtered header; an *Info* sheet (title, exported-at, filters, row count); 200 000-row cap. |
| PDF | `reportlab` | Landscape Letter, repeated header, "Page n of m", columns split into groups past 20; Helvetica only (other characters become `?`); **1 500-row cap, HTTP 413 beyond it**; PIN and password columns are left out. |
| QuickBooks `.IIF` | `Timesheet/iif.py` | Separate, timesheet-only endpoint; layout matched to the owner's own QuickBooks sample. |

Two render endpoints (`POST /api/dashboard/export/render`, `POST /api/timesheet/export/render`) format a table **the page already holds**: the server reads nothing for them and only formats what the
caller posts, which is why any signed-in, active account may use the Timesheet one.

The Timesheet package reaches the engine through `Timesheet.routes._hub_module("export_formats")`, the same way it reaches `ts_queue`, to avoid a circular import.

## Consequences

**Positive** — one place to fix formatting; consistent look and filters across twelve menus; existing CSV consumers unaffected; the new libraries are bundled so the client installs nothing.

**Negative / accepted**
- **CSV formula injection (Security S-20).** Because CSV bytes must not change, a cell beginning with `=`, `+`, `-` or `@` is written as-is. Text typed by workers (timesheet notes, job names) or by customers can become a spreadsheet formula when the file is opened in Excel. XLSX is safe (text stored as strings); CSV is not.
- **PIN columns are in the CSV and Excel exports** of the workers and users lists (only the PDF omits them) — see [ADR-0015](0015-owner-visible-timesheet-pins-shared-with-access.md).
- The render endpoints trust the posted table: a signed-in user can produce a branded PDF/Excel of arbitrary content. They can only format what the caller holds, so this is a provenance concern, not a data leak.
- PDF is limited to 1 500 rows and a single built-in font; large or non-Latin exports must use Excel or CSV.
- Two new runtime dependencies (`openpyxl`, `reportlab`) must be present in `requirements.txt` **and** collected in `hub.spec`, or the frozen exe fails to import them ([Development guide](../../engineering/DEVELOPMENT-GUIDE.md#add-a-python-dependency)).

## Alternatives considered

| Option | Why not |
|---|---|
| Keep per-endpoint CSV and add Excel/PDF to each | Twelve implementations to keep consistent. |
| Prefix risky CSV cells with `'` now | Changes bytes other tools read; deferred, see [Roadmap](../../ROADMAP.md). |
| Client-side export in the browser | Cannot read data the page does not hold; PDF fidelity varies by browser. |

## Evidence

`access-hub/export_formats.py`, `Timesheet/iif.py`, `Timesheet/routes.py` (`/export/render`, `/export.iif`), `access-hub/golden_exports/*.csv`;
`test_export_formats.py`, `test_export_formats_routes.py`, `test_export_render.py`, `test_export_menus_everywhere.py`, `Timesheet/tests/test_iif_export.py`,
`Timesheet/tests/test_iif_sample_format.py`.
