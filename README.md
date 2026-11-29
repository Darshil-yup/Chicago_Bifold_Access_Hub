<div align="center">

<img src="access-hub/static/invoice_logo.png" alt="Chicago BiFold" width="360"/>

# Access Hub

### A shop-floor operations platform built around a legacy Microsoft Access database

**Phones, tablets and office PCs work against one reliable gateway. The company's long-standing Access database stays the system of record and is never written to by more than one process.**

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React Native](https://img.shields.io/badge/React_Native-Expo_54-000020?logo=expo&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
![MS Access](https://img.shields.io/badge/MS_Access-ODBC-A4373A?logo=microsoftaccess&logoColor=white)
![Netlify](https://img.shields.io/badge/Netlify-Functions-00C7B7?logo=netlify&logoColor=white)
![Tests](https://img.shields.io/badge/tests-2%2C800%2B-2EA44F)
![Windows](https://img.shields.io/badge/Windows-Installer_%2B_Service-0078D6?logo=windows&logoColor=white)

<img src="docs/screenshots/02-dashboard.png" alt="Owner dashboard" width="900"/>

</div>

---

## Contents

- [The problem](#the-problem)
- [What I built](#what-i-built)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Modules](#modules)
- [Engineering highlights](#engineering-highlights)
- [Tech stack](#tech-stack)
- [Repository map](#repository-map)
- [Run it locally](#run-it-locally)
- [Documentation](#documentation)

---

## The problem

A manufacturer of aluminium bi-fold doors runs its whole business on a shared **Microsoft Access** database on a file server:
jobs, parts, purchasing, contacts and inquiries. Around it the business had grown a set of **macro-driven Excel workbooks**
for timesheets, quotes, invoices, packing slips and crate labels, each of which only one person could open at a time.

- Warehouse staff could not record stock movements from the floor; everything was typed in later from paper.
- Several people writing to one `.accdb` file over the network risked corrupting it.
- Quotes and invoices were rebuilt by hand in Excel for every job.
- Customer follow-up depended on someone remembering to send an e-mail.

## What I built

A **single gateway service (the Hub)** is the only process that ever writes to Access. Everything else talks to the Hub.

| | |
|---|---|
| 📱 **Worker app** | A React Native / Expo app for phones and tablets: requisitions, receiving, make-to-order pulls and cycle counts, with QR scanning and an offline outbox |
| 🗂️ **Owner dashboard** | A web console for the queue, parts, contacts, purchasing, invoices, inquiries, timesheets, users and e-mail, with exports to CSV, Excel and PDF |
| ⏱️ **Timesheet** | Replaces the shared workbook: clock in/out terminal, weekly grid, weekly sign-off, time off with balances, role-based access and QuickBooks `.IIF` export |
| 🧾 **Documents** | The office's Excel sheets rebuilt as generated PDFs: quote, deposit, final and card invoices, packing slip, install cover, crate labels, purchase orders and the hardware price list |
| ✉️ **Customer follow-up** | Scheduled reminder e-mails with a small hosted answer page (Netlify Functions); the Hub pulls answers outbound, so the shop network is never exposed |
| 📦 **Delivery** | A one-click Windows installer (PyInstaller + Inno Setup + NSSM service), hash-verified update packages with automatic rollback, and a database upgrade tool |

## Screenshots

### Owner dashboard (web)

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/01-login.png" alt="Sign in"/><p align="center"><b>Unified sign-in</b>: owner password or employee PIN</p></td>
    <td width="50%"><img src="docs/screenshots/02-dashboard.png" alt="Overview"/><p align="center"><b>Overview</b>: live queue health and sync control</p></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/03-parts.png" alt="Parts"/><p align="center"><b>Parts</b>: catalogue, price list, hardware price sheet</p></td>
    <td><img src="docs/screenshots/04-contacts.png" alt="Contacts"/><p align="center"><b>Contacts</b>: customers, vendors and contractors</p></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/05-invoices.png" alt="Invoices"/><p align="center"><b>Invoices</b>: deposit, final and card invoices with job balances</p></td>
    <td><img src="docs/screenshots/06-purchasing.png" alt="Purchasing"/><p align="center"><b>Purchasing</b>: quote requests and purchase orders per vendor</p></td>
  </tr>
</table>

### Worker app (mobile)

<table>
  <tr>
    <td><img src="inventory/assets/screenshots/1_login_screen.png" width="200" alt="Login"/></td>
    <td><img src="inventory/assets/screenshots/2_dashboard.png" width="200" alt="Home"/></td>
    <td><img src="inventory/assets/screenshots/3_requisition_parts_list.png" width="200" alt="Requisition"/></td>
    <td><img src="inventory/assets/screenshots/7_inventory_cycle_count.png" width="200" alt="Cycle count"/></td>
  </tr>
  <tr>
    <td align="center">PIN login</td><td align="center">Choose a transaction</td><td align="center">Requisition (dark mode)</td><td align="center">Cycle count</td>
  </tr>
</table>

### Generated documents (replacing the Excel workbook)

<table>
  <tr>
    <td width="33%"><img src="docs/screenshots/11-quote.png" alt="Quote"/><p align="center"><b>Quote</b></p></td>
    <td width="33%"><img src="docs/screenshots/10-deposit-invoice.png" alt="Deposit invoice"/><p align="center"><b>Deposit invoice</b></p></td>
    <td width="33%"><img src="docs/screenshots/13-purchase-order.png" alt="Purchase order"/><p align="center"><b>Purchase order</b></p></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/12-crate-labels.png" alt="Crate labels"/><p align="center"><b>Crate labels</b> (four per crate)</p></td>
    <td colspan="2"><img src="docs/screenshots/14-hardware-price-list.png" alt="Hardware price list"/><p align="center"><b>Hardware price list</b></p></td>
  </tr>
</table>

> All names, figures and contact details in these screenshots are fictional demo data.

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        APP["📱 Worker app<br/>React Native / Expo"]
        WEB["🖥️ Owner dashboard<br/>HTML + vanilla JS"]
        TS["⏱️ Timesheet<br/>clock terminal and weekly grid"]
    end

    subgraph HUB["Hub (FastAPI, one Windows service)"]
        API["REST API<br/>auth, roles, validation"]
        Q[("Write queue<br/>SQLite WAL")]
        M[("Read mirror<br/>SQLite")]
        W["Single writer<br/>sync runner"]
        R["Mirror refresh"]
        MAIL["Mail and<br/>follow-up scheduler"]
        PDF["Document engine<br/>ReportLab"]
    end

    ACC[("Microsoft Access<br/>system of record<br/>on the file server")]
    NET["☁️ Follow-up page<br/>Netlify Functions"]
    CUST["Customer"]

    APP --> API
    WEB --> API
    TS --> API
    API --> Q
    API --> M
    API --> PDF
    Q --> W --> ACC
    ACC --> R --> M
    MAIL -- outbound pull only --> NET
    CUST --> NET
```

### How one submission reaches Access

```mermaid
sequenceDiagram
    autonumber
    actor W as Worker
    participant A as Worker app
    participant H as Hub API
    participant Q as Queue (SQLite)
    participant S as Sync runner
    participant X as MS Access

    W->>A: Submit requisition
    A->>H: POST /api/queue (idempotency key)
    H->>H: Validate, resolve part / project / employee
    H->>Q: Persist (survives reboot and Wi-Fi loss)
    H-->>A: 201 queued
    loop every sync interval
        S->>Q: Claim pending rows (one batch at a time)
        S->>X: Insert through a single ODBC writer
        alt Access accepted the row
            X-->>S: committed
            S->>Q: Mark synced
        else bad data (unknown part, closed job ...)
            S->>Q: Park as "needs review" for the owner
        end
    end
```

### Data ownership

```mermaid
flowchart TB
    subgraph Access["MS Access (source of truth)"]
        T1[Jobs and inquiries]
        T2[Parts and finishes]
        T3[Contacts]
        T4[Purchase documents]
        T5[Invoices and payments]
        T6[Timesheets, time off, access levels]
    end
    subgraph Hub["Hub (rebuildable)"]
        C1[Read mirror]
        C2[Write queue]
        C3[Local caches]
    end
    Access -- refreshed every few minutes --> C1
    C2 -- drained by the single writer --> Access
    Access -. rebuilt on start .-> C3
```

Losing the Hub PC loses very little: the mirror and caches rebuild from Access, and the queue is the only thing that has to survive, which is why it lives in a durable SQLite file.

## Modules

| Module | What it does |
|---|---|
| **Inventory queue** | Requisitions, receiving, make-to-order pulls and cycle counts from the worker app. Idempotent submission, offline outbox in the app, drafts for counts that need review |
| **Timesheet** | Clock terminal, weekly grid, weekly submit / approve / lock, paid-time-off balances, approvals, supervisor views, rounding rules, exports to CSV, Excel, PDF and QuickBooks IIF |
| **Inquiries and follow-up** | The quote pipeline from Access, reminder schedules, do-not-contact lists, rate-limited customer answers through a hosted page, and alerts back to the office |
| **Contacts** | Search, filter, edit and documents for customers, vendors and contractors, with duplicate protection |
| **Parts** | Catalogue with part cards, numbering rules per part type, pictures and documents, price list, and the customer hardware price sheet |
| **Purchasing** | Quote requests and purchase orders, filed as PDFs into each vendor's folder using the company's naming rules |
| **Invoices** | Deposit, final and credit-card invoices with tax and freight rules, payments, job balances, and the quote, packing slip, install cover and crate label sheets |
| **Operations** | `/health` endpoint, sync history, queue retention, rotating logs, user and PIN administration, owner login lockout |
| **Installer and updates** | First-run wizard, Windows service, hash-verified update packages with automatic rollback, a database upgrade tool with preview, backup and verify |

## Engineering highlights

- **One writer, by design.** Access corrupts easily under concurrent network writes, so every write goes through one queue and one sync runner, with a process-wide lock so manual and automatic syncs can never overlap.
- **Never lose a submission.** Requests are written to SQLite before the app is told "queued". Client idempotency keys stop double-taps and retries from creating duplicates.
- **Bad data does not block good data.** A row that cannot be filed (unknown part, closed job) is parked for the owner with a live "what would happen" preview, and the rest of the queue keeps flowing.
- **Living with a quirky engine.** The Access driver can hide a fresh commit for a few seconds, so the Hub re-reads after writing and merges recent local saves with what Access reports.
- **Security in depth.** Signed session cookies and worker tokens with a random per-install key, PBKDF2-hashed PINs, login lockout per client address, revocable sign-out, secrets kept out of logs, a rate-limited public answer page, and no inbound access to the shop network.
- **Money handled carefully.** Invoice maths uses `Decimal` with explicit rounding and matches the original Excel formulas, including card fees and freight mark-up.
- **Tested like production software.** More than 2,800 automated tests (pytest and the Node test runner) cover the API, sync engine, document layouts, installer, updater and the hosted page. Tests run against an isolated copy of the database and never touch live data.
- **Shippable to a non-technical client.** A guided installer, an in-place updater with rollback, and a database upgrade tool that previews every change, backs up first and verifies afterwards.

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.10, FastAPI, Pydantic v2, Uvicorn, pyodbc (Access ODBC), SQLite (WAL) |
| Documents | ReportLab (PDF), openpyxl (Excel), CSV, QuickBooks IIF |
| Web dashboard | Server-rendered HTML, vanilla JavaScript, responsive CSS with light and dark themes |
| Mobile app | React Native 0.81, Expo 54, TypeScript, Expo Router, offline outbox |
| Hosted page | Netlify Functions (Node), signed tokens, rate limiting |
| Packaging | PyInstaller, Inno Setup, NSSM Windows service, PowerShell release scripts |
| Testing | pytest (unit, integration and end-to-end against a database copy), Node test runner |

## Repository map

```mermaid
flowchart LR
    R(("repo")) --> AH["access-hub/<br/>FastAPI Hub, sync engine,<br/>dashboard, documents, tests"]
    R --> INV["inventory/<br/>Expo worker app"]
    R --> TSM["Timesheet/<br/>timesheet module"]
    R --> FU["followup/<br/>hosted answer page"]
    R --> DEP["deploy/<br/>installer, updater,<br/>manager, DB tools"]
    R --> DOC["docs/<br/>architecture, security,<br/>operations, ADRs"]
```

| Path | Purpose |
|---|---|
| [`access-hub/`](access-hub/README.md) | The Hub: API, auth, queue, mirror, Access writer, dashboard, documents, tests |
| [`inventory/`](inventory/README.md) | Cross-platform worker app (React Native / Expo) |
| [`Timesheet/`](Timesheet/README.md) | Weekly timesheet, clock terminal, time off, reports |
| [`followup/`](followup/README.md) | Customer answer page and its Netlify functions |
| [`deploy/`](deploy/installer/README.md) | Windows installer, update packages, Manager app, database upgrade tool |
| [`docs/`](docs/README.md) | Architecture, data model, security, operations, release, decision records, API reference |

## Run it locally

```bash
cd access-hub
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Open <http://127.0.0.1:8000/dashboard> for the owner console and <http://127.0.0.1:8000/docs> for the interactive API reference.
Without an Access database configured, the Hub still starts and serves its pages; the Access-backed views say so.

Run the tests:

```bash
cd access-hub && pytest -q          # Hub
cd .. && pytest Timesheet/tests -q  # Timesheet
```

A small set of end-to-end sync tests writes to a local copy of the Access database and is meant to run on the development machine that has one.

## Documentation

| Audience | Read |
|---|---|
| Engineers | [Architecture](docs/architecture/ARCHITECTURE.md) · [Data architecture](docs/architecture/DATA-ARCHITECTURE.md) · [Decision records](docs/architecture/adr/README.md) · [Development guide](docs/engineering/DEVELOPMENT-GUIDE.md) · [Testing strategy](docs/engineering/TESTING-STRATEGY.md) |
| Operators | [Runbook](docs/RUNBOOK.md) · [Monitoring](docs/operations/MONITORING-AND-ALERTING.md) · [Backup and recovery](docs/operations/BACKUP-AND-DISASTER-RECOVERY.md) · [Configuration](docs/operations/CONFIGURATION-REFERENCE.md) |
| Security | [Security and threat model](docs/security/SECURITY.md) · [API reference](docs/api/API-REFERENCE.md) · [Security policy](SECURITY.md) |
| Release | [Deployment and release](docs/release/DEPLOYMENT-AND-RELEASE.md) · [Client install guide](deploy/installer/CLIENT-INSTALL.md) · [Changelog](CHANGELOG.md) |

---

<div align="center">

Built by **[Darshil Amalkar](https://github.com/Darshil-yup)** as the developer for a manufacturing client.<br/>
Client data, credentials and database files are not part of this repository; names and figures in tests and screenshots are fictional.

</div>
