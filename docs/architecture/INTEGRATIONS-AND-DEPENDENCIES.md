# Integrations and dependencies

| | |
|---|---|
| **Status** | Current — verified against the code on 2026-11-20 (branch `refactor/access-gateway`, through `464b8c1`) |
| **Audience** | Architects, security reviewers, whoever manages the client's IT relationships and accounts |
| **Companion docs** | [Architecture](ARCHITECTURE.md) · [ADR-0014](adr/0014-hosted-follow-up-page-with-outbound-pull.md) · [Security](../security/SECURITY.md) · [Data privacy](../security/DATA-PRIVACY.md) · [Network setup](../NETWORK_SETUP.md) |

This is the register of everything the Hub depends on or talks to that it does not own. For each: what flows, in which direction, what happens when it is unavailable, and who holds the account.

---

## 1. Integration map

```mermaid
flowchart LR
    subgraph Shop["Shop LAN"]
        HUB(["Access Hub<br/>Hub PC :8000"])
        ACC[("DBMS_be.accdb<br/>file share, ODBC/ACE")]
        DEV["Phones, PCs, owner browser"]
    end
    subgraph Internet["Internet - outbound only from the Hub"]
        SMTP["Mail provider<br/>SMTP 587 / 465"]
        NET["Hosted follow-up page<br/>Netlify site + Blobs"]
    end
    CUST["Customers"]
    QB["QuickBooks<br/>manual .IIF import"]
    TS["Tailscale<br/>optional remote admin path"]

    DEV --> HUB
    HUB <-->|"ODBC, single writer"| ACC
    HUB -->|"send mail"| SMTP
    SMTP --> CUST
    CUST -->|"opens link, answers"| NET
    HUB -->|"pull answers every 60 s<br/>HTTPS, Bearer key"| NET
    HUB -. "file download by a person" .-> QB
    TS -. "admin link in emails" .-> HUB
```

## 2. Runtime integrations

| # | System | Direction and protocol | Data exchanged | Authentication | If it is unavailable | Owner / account |
|---|---|---|---|---|---|---|
| **I-1** | **Microsoft Access database** (`DBMS_be.accdb`) | Hub ↔ file share. ODBC through the 64-bit ACE driver, SMB to the share | Everything: transactions, timesheets, contacts, settings, email, follow-ups ([ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)) | Windows identity of the service (`LocalSystem` or a named share account) with Modify on the **folder** | Writes queue; reads keep serving the last copy; `/health` goes `degraded`; the admin is emailed (if `/health` is polled) | Client IT / owner |
| **I-2** | **Mail provider (SMTP)** | Hub → provider, TCP 587 (STARTTLS) or 465 (SSL). Port 25 is not used | Alert emails and customer follow-up emails | Mailbox username and password; password stored DPAPI-encrypted | Messages wait in the outbox and retry (1 m · 5 m · 30 m · 2 h, 4 attempts, then flagged) | Client IT; sending domain's SPF/DKIM |
| **I-3** | **Hosted follow-up page** (Netlify: static page, two functions, Blobs store) | Hub → Netlify, HTTPS outbound, every `FOLLOWUP_PULL_SECONDS` (60). **No inbound path to the Hub** | Customer answers: inquiry id, chosen option, reasons, free-text note, time | `FOLLOWUP_PULL_KEY` as a Bearer token; links signed with `FOLLOWUP_SECRET` | Answers wait on Netlify until collected; the page still records them; links keep working for 120 days | Whoever owns the Netlify account and the DNS name |
| **I-4** | **Customers' mail clients and browsers** | Customer → Netlify page (not the Hub) | The signed link and the answer | Signed token (HMAC-SHA256, purpose-bound) | n/a | — |
| **I-5** | **QuickBooks** | File only: a person downloads `.IIF` (and CSV/Excel) and imports it | Timesheet lines in the owner's real QuickBooks layout | None — no live connection | Nothing depends on it | Bookkeeper |
| **I-6** | **Tailscale** (optional) | Network overlay; the Hub does not call it. An admin-email link can use the Tailscale address (`admin_url_mode`) | Admin review links | Tailscale's own access control | Links fall back to the office-Wi-Fi address | Owner |
| **I-7** | **Windows DPAPI** | Local API | SMTP password encryption | Windows account of the service | A service-account change makes the stored password unreadable; re-enter it | Hub PC admin |
| **I-8** | **Outlook templates** | File import (`.oft`, `.msg`, `.html`, text) via `olefile` | Mail template text and inline images | None | Import only; nothing depends on it | Owner |
| **I-9** | **Google Maps** | A link opened in the *user's* browser from the Contacts map button | The contact's address in a URL | None | n/a — the Hub makes no call | — |

**What the Hub does not call:** the ZIP lookup in Contacts reads the local Access table `T_Zip`; there is no geocoding, analytics, error-reporting or licence server. The only outbound web request the running Hub makes is the follow-up pull.

## 3. Network requirements by integration

| Need | Port | Applies when |
|---|---|---|
| Phones and PCs → Hub | TCP 8000 inbound on the Hub PC | Always |
| Hub PC → file share | SMB (TCP 445) | Database on a share |
| Hub PC → mail provider | TCP 587 or 465 outbound | Email enabled |
| Hub PC → `*.netlify.app` or the company domain | TCP 443 outbound | Follow-up page set up |
| Hub PC → Tailscale | per Tailscale | Remote admin links used |

## 4. Build-time and packaging dependencies

| Component | Used for | Notes |
|---|---|---|
| Python 3.10+ (64-bit) | Hub, installer wizard, updater | Build environment is 3.10.11; bundled into the exe, so the client installs none |
| **Microsoft Access Database Engine 2016 (x64)** | The ODBC driver | Placed by hand in `deploy/installer/vendor/`; installed silently only if no Access driver is registered; incompatible with opposite-bitness Office |
| Inno Setup 6 | `AccessHub-Setup-<ver>.exe` | |
| PyInstaller | Freezes the Hub, wizard, updater, DB-upgrade tool, Manager | `hub.spec`, `manager.spec` |
| NSSM | Windows service wrapper | Bundled |
| **pywebview + Microsoft Edge WebView2** | The Access Hub Manager window | Falls back to a plain window without WebView2 |
| Node 20+, Expo | Building the worker web bundle (`deploy/build-web.ps1`) | Dev machine only; the Hub PC never needs Node |
| Node + `@netlify/blobs`, Netlify CLI | The hosted follow-up page | Separate deploy ([Deployment](../release/DEPLOYMENT-AND-RELEASE.md)) |

## 5. Python runtime packages (`access-hub/requirements.txt`)

| Package | Why |
|---|---|
| `fastapi`, `uvicorn[standard]`, `pydantic`, `jinja2`, `python-multipart` | Web framework, validation, templates, form and file-upload parsing |
| `pyodbc` | Access via ODBC |
| `python-dotenv` | `.env` loading in development |
| `segno` | Pure-Python QR code for worker onboarding |
| `olefile` | Reading Outlook `.oft` / `.msg` templates |
| `openpyxl`, `reportlab` | Excel and PDF exports ([ADR-0016](adr/0016-one-export-engine-with-byte-stable-csv.md)) |
| `httpx`, `pytest`, `psutil` | Test tooling that is in the *runtime* file (see [Roadmap R-17](../ROADMAP.md)) |

Most are floating (`>=`) except `segno`, `openpyxl` and `reportlab`. There is no lock file and no automated vulnerability scan ([Security S-15](../security/SECURITY.md#7-known-gaps-and-accepted-risks)). The frozen exe must also *collect* any dynamically imported package in `hub.spec`.

## 6. Concentration risks

| Dependency | Why it matters | Mitigation today | Gap |
|---|---|---|---|
| One Hub PC | Single point of failure for capture | Durable queue, device outbox, auto-start service | No warm spare; backup gaps ([Backup and DR](../operations/BACKUP-AND-DISASTER-RECOVERY.md)) |
| One Access file on one share | The business record; now also Hub configuration | Single writer; upgrade tool makes a backup | Share permissions are part of the Hub's security perimeter ([S-19](../security/SECURITY.md#7-known-gaps-and-accepted-risks)) |
| One Netlify account | Holds the public follow-up page and its two secrets | Page holds answers only transiently | No documented second owner; DNS and account recovery are outside the repo |
| One mail mailbox | All outbound mail | Daily cap per sender; durable outbox | A blocked or rate-limited mailbox stops alerts *and* follow-ups |
| One maintainer | Every build, release and secret | This documentation set | Bus factor ([Roadmap §5](../ROADMAP.md)) |
