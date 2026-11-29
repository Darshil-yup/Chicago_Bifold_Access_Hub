# ADR-0012: Weeks follow Excel's `WEEKNUM`, and `week_start` is the canonical key

| | |
|---|---|
| **Status** | Accepted |
| **Date** | 2026-09 (Timesheet module) |

## Context

The Excel workbook the timesheet replaced keyed everything on `WEEKNUM(TODAY(), 1)`: weeks start on **Sunday** and week 1
is the week containing 1 January. That is not ISO 8601. Using `date.isocalendar()` would shift roughly a third of the
imported rows by a week and break every figure payroll had already checked. The workbook also stored a week number
**without a year**, so week 45 of 2025 and week 45 of 2026 were the same key.

## Decision

- `Timesheet/weeks.py` implements Excel's convention and is tested against the workbook's own numbers.
- The canonical time key is **`week_start`**, the actual Sunday as an ISO date. `week_no` and `year` are carried alongside for display and for reproducing the workbook's reports.
- The missing year was **recovered from the entry ID**: the workbook built IDs as `EmpID & Format(Now(), "yymmdss") & row`, so the digits after the employee prefix are the year the row was saved.
- Access mirrors the same shape: `T_TimeSheetList` is keyed `EmpID_YY_WK` (for example `2043_26_40`), made unique by the upgrade tool.

## Consequences

**Positive** — historical figures match the workbook; no year collision; the key is human-readable.

**Negative / accepted**
- Anyone reaching for ISO week functions will be wrong; `weeks.py` is the only place week arithmetic belongs.
- Weeks that straddle New Year follow Excel's rules and look odd next to ISO calendars.
- The entry-ID year recovery exists for the one-time workbook import; going forward the `week_start` date itself carries the year.

## Evidence

`Timesheet/weeks.py`, `Timesheet/db.py` (schema comments), `Timesheet/import_workbook.py`; `Timesheet/tests/test_timesheet.py`;
[Timesheet README](../../../Timesheet/README.md) (*Design notes*).
