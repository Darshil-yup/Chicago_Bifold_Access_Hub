<div align="center">

# Chicago BiFold — Access Hub

**An offline-tolerant gateway that turns a legacy MS Access database into a modern, multi-device inventory and timesheet platform.**

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React Native](https://img.shields.io/badge/React_Native-Expo-000020?logo=expo&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
![MS Access](https://img.shields.io/badge/MS_Access-ODBC-A4373A?logo=microsoftaccess&logoColor=white)
![Windows Service](https://img.shields.io/badge/Windows-Service_Installer-0078D6?logo=windows&logoColor=white)

![Architecture](docs/images/architecture.svg)

</div>

## The problem

A manufacturing client runs its business on a shared Microsoft Access database. Warehouse staff needed to
record requisitions, receiving, make-to-order pulls and cycle counts from phones, and the shop floor tracked
time in a macro-driven Excel workbook that only one person could open at a time. Letting phones write into an
`.accdb` file directly is a good way to corrupt it.

## The solution

The **Hub** is the single process that talks to Access. Everything else talks to the Hub.

- **Durable write queue.** Submissions are validated, stored in SQLite, and drained into Access on a timer by one
  writer. Wi-Fi drops, reboots and Access file locks do not lose or duplicate rows.
- **Fast read mirror.** Parts, projects and images are served from a local mirror rebuilt from Access, so the app
  stays quick regardless of file-server latency.
- **Bad data is parked, not blocking.** A row that cannot be resolved lands in a "needs review" list the owner clears
  from the dashboard; the rest of the queue keeps flowing.
- **Timesheet module.** Replaces the shared workbook: a clock-in/out terminal, a weekly grid, weekly sign-off, time off with balances and approvals, role-based access levels, reports and exports (CSV, Excel, PDF, QuickBooks `.IIF`) — all recorded in Access.
- **Quotes and customer follow-up.** The inquiry pipeline from Access, scheduled reminder emails, and a small hosted page where customers answer; the Hub pulls answers outbound, so the shop network is never exposed to the internet.
- **Contacts.** The company's `T_Contacts` list with search, edit, attached documents and export.
- **Access holds the records.** Hub settings, email, follow-ups, access levels, sign-off and time off are recorded in Access, so losing the Hub PC loses very little.
- **One-click Windows installer.** Inno Setup + PyInstaller + NSSM: no Python, no batch files, a first-run wizard,
  a post-install health check, and in-place `.hubpkg` updates that are hash-verified and roll back automatically on failure.

![Offline sync](docs/images/offline-sync.svg)

## Highlights

| Area | What was built |
|---|---|
| **Backend** | FastAPI service, single-writer Access gateway over ODBC, SQLite queue and mirror, auth with roles |
| **Reliability** | Idempotent sync, mid-sync-kill recovery, bad-row isolation, `/health` endpoint, rotating logs |
| **Frontend** | React Native / Expo app (web build served by the Hub), QR scanner, searchable part picker |
| **Operations** | Owner dashboard, sync preview and control, user and PIN administration, runbook |
| **Delivery** | Windows installer, update packages applied through a windowed Manager, database upgrade and data-merge tools with backups, client install guide and go-live checklist |
| **Quality** | ~2,300 automated tests across the Hub, Timesheet, installer/updater/Manager and the hosted page; tests are isolated from the dev database |

## Screenshots

<table>
  <tr>
    <td><img src="inventory/assets/screenshots/1_login_screen.png" width="220" alt="Login"/></td>
    <td><img src="inventory/assets/screenshots/2_dashboard.png" width="220" alt="Dashboard"/></td>
    <td><img src="inventory/assets/screenshots/3_requisition_parts_list.png" width="220" alt="Requisition parts list"/></td>
  </tr>
  <tr>
    <td align="center">PIN login</td><td align="center">Home dashboard</td><td align="center">Requisition</td>
  </tr>
  <tr>
    <td><img src="inventory/assets/screenshots/6_mto_pulled_status.png" width="220" alt="MTO"/></td>
    <td><img src="inventory/assets/screenshots/7_inventory_cycle_count.png" width="220" alt="Cycle count"/></td>
    <td><img src="inventory/assets/screenshots/4_requisition_edit_item_light.png" width="220" alt="Edit item"/></td>
  </tr>
  <tr>
    <td align="center">Make-to-order status</td><td align="center">Cycle count</td><td align="center">Edit item</td>
  </tr>
</table>

## How a request flows

```mermaid
sequenceDiagram
    autonumber
    actor W as Worker
    participant A as App (Expo)
    participant H as Hub (FastAPI)
    participant Q as Queue (SQLite)
    participant X as MS Access

    W->>A: Submit requisition
    A->>H: POST /api/queue
    H->>H: Validate, resolve part / project / employee
    H->>Q: Persist (survives reboot)
    H-->>A: 200 queued
    loop every sync interval
        H->>Q: Claim ready rows
        H->>X: Single-writer ODBC insert
        X-->>H: Committed
        H->>Q: Mark synced
    end
```

## Repository map

```mermaid
flowchart LR
    R[repo] --> AH[access-hub/<br/>FastAPI Hub, sync, tests]
    R --> INV[inventory/<br/>Expo worker app]
    R --> TS[Timesheet/<br/>timesheet module]
    R --> DEP[deploy/<br/>installer, scripts, web build]
    R --> DOC[docs/<br/>runbook, analysis, plans]
    DEP --> INS[installer/<br/>Inno Setup + PyInstaller + NSSM]
```

| Path | Purpose |
|---|---|
| [`access-hub/`](access-hub/README.md) | The Hub: API, auth, queue, mirror, Access writer, console, tests |
| [`inventory/`](inventory/README.md) | Cross-platform worker app (React Native / Expo) |
| [`Timesheet/`](Timesheet/README.md) | Weekly timesheet, clock terminal, reports |
| [`deploy/installer/`](deploy/installer/README.md) | One-click Windows installer and update packages |
| [`docs/`](docs/README.md) | Architecture, security, operations, release, testing, roadmap, decision records, API reference |

## Quick start (development)

```bash
cd access-hub
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Open <http://127.0.0.1:8000/docs> for the API, `/dashboard` for the owner console.
Tests point at an isolated development database and never touch the live Access file:

```bash
cd access-hub && pytest -q
```

## Documentation

Everything is indexed in [`docs/README.md`](docs/README.md). The essentials:

| Audience | Read |
|---|---|
| New engineers | [Architecture](docs/architecture/ARCHITECTURE.md) · [Data architecture](docs/architecture/DATA-ARCHITECTURE.md) · [Decision records](docs/architecture/adr/README.md) · [Development guide](docs/engineering/DEVELOPMENT-GUIDE.md) · [Glossary](docs/GLOSSARY.md) |
| Operators | [Runbook](docs/RUNBOOK.md) · [Monitoring](docs/operations/MONITORING-AND-ALERTING.md) · [Backup and DR](docs/operations/BACKUP-AND-DISASTER-RECOVERY.md) · [Network setup](docs/NETWORK_SETUP.md) · [Configuration](docs/operations/CONFIGURATION-REFERENCE.md) |
| Installing / releasing | [Deployment and release](docs/release/DEPLOYMENT-AND-RELEASE.md) · [Client install guide](deploy/installer/CLIENT-INSTALL.md) · [Database upgrade](deploy/installer/DATABASE-UPGRADE.md) · [Required Access changes](docs/CLIENT_DATABASE_CHANGES.md) |
| Security reviewers | [Security and threat model](docs/security/SECURITY.md) · [API reference](docs/api/API-REFERENCE.md) · [Security policy](SECURITY.md) |
| Quality | [Testing strategy](docs/engineering/TESTING-STRATEGY.md) · [Manual test plan](docs/MANUAL-TEST-PLAN.md) |
| Decision makers | [Roadmap and technical debt](docs/ROADMAP.md) · [Business and risk analysis](docs/BUSINESS-ANALYSIS.md) *(2026-09 snapshot)* · [Changelog](CHANGELOG.md) |
| Components | [Hub](access-hub/README.md) · [Timesheet](Timesheet/README.md) · [Worker app](inventory/README.md) · [Installer](deploy/installer/README.md) |

## Engineering notes

- Access is the system of record. The Hub never lets a second writer in, and re-checks after commit because the
  ACE engine can hide fresh commits for a few seconds.
- The queue and mirror are plain SQLite, so the whole system runs on one ordinary Windows PC.
- Secrets, databases and client data are excluded from version control (see `.gitignore`).
