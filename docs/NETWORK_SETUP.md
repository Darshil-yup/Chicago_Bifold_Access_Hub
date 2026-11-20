# Network setup: one Hub PC, every PC on the network

## How it works

```
  Office PC (browser / Access) ─┐
  Warehouse PC (browser)        ├──► Hub PC  ──► DBMS_be.accdb  (the one shared database)
  Phones / tablets (browser)    ┘   service on port 8000
```

 
```mermaid
flowchart LR
    O[Office PC<br/>browser or Access] --> HUB
    W[Warehouse PC<br/>browser] --> HUB
    P[Phones and tablets<br/>browser] --> HUB
    HUB[Hub PC<br/>service on :8000] --> DB[(DBMS_be.accdb<br/>shared database)]
    O -. direct, front-end only .-> DB
```

- **Install the Hub (service) on one always-on PC.** That is the only install.
- **Every other PC needs no install.** Open `http://<hub-ip>:8000/` in a browser (worker app), `/timesheet` (timesheet), `/timesheet/clock` (clock terminal) or `/dashboard` (console).
- Only the Hub PC talks to the database for the worker app, so warehouse PCs need **no** access to the database file.
- **Office PCs that open the database in Microsoft Access directly** (the front-end) do need access to the shared file. Sections 2 and 3 cover that.

## 1. Where the database lives

| Option | Hub's `ACCESS_DB_PATH` | Notes |
|---|---|---|
| **A. On the Hub PC (simplest)** | the local path, e.g. `D:\Database\DBMS_be.accdb` | The service runs as `LocalSystem`; no service account needed. Share the folder for the office PCs (section 2). |
| **B. On a file server** | the UNC path, `\\SERVER\Database\DBMS_be.accdb` | The service **must** run as an account with Modify rights on that share (the installer asks). `LocalSystem` cannot reach most shares. |

Never use a mapped drive letter (`Z:`) for the service: a Windows service cannot see them. The installer rewrites mapped drives to UNC automatically, but a local disk letter such as `D:` is kept as is.

## 2. Share the folder (once, on the PC or server holding the database)

Access needs **Modify rights on the whole folder**, not only on the file: every user creates and deletes the `DBMS_be.laccdb` lock file there. Missing folder rights is the most common cause of "database is read-only" or "could not lock file".

In an elevated PowerShell on that machine (preview first with `-WhatIf`):

```powershell
.\deploy\share-database.ps1 -Folder D:\Database -Users 'DOMAIN\Office Staff','DOMAIN\hubservice' -WhatIf
.\deploy\share-database.ps1 -Folder D:\Database -Users 'DOMAIN\Office Staff','DOMAIN\hubservice'
```

It grants Modify on the folder (NTFS and share), turns off client caching for the share, and prints the `\\PC\Database\...` path. It refuses to overwrite an existing share.

## 3. Office PCs that use Access directly

- Link the front-end (`DBMS.accdb`) to the **UNC** path (`\\HUBPC\Database\DBMS_be.accdb`), using the Linked Table Manager. A UNC link works on every PC; a drive letter only works where that letter is mapped.
- Several people can have the database open at once. The Hub's writes wait and retry if a user is holding the same record (about 5 s per attempt, then the transaction stays safely queued and is retried automatically, never lost).
- **Do not open the database "Exclusive".** It blocks the Hub, and `/health` reports it.
- Use a wired network connection for the PCs that run Access against the share. Wi-Fi drops can corrupt an Access file mid-write.

## 4. The Hub PC

- A **fixed IP** (set a DHCP reservation on the router). Phones and the QR code point at it.
- **Sleep: Never** (on mains power). If it sleeps, every other PC loses the Hub. `network-check.ps1` warns about this.
- Its network profile should be **Private or Domain**, not Public. The older PowerShell path (`deploy/install.ps1`) limits the TCP 8000 firewall rule to those profiles, but the **packaged installer's rule uses `profile=any`**, so on a Public profile the Hub would still be reachable. Until the installer is fixed, tighten the rule yourself: `netsh advfirewall firewall set rule name="Chicago BiFold Access Hub" new profile=domain,private` ([Security S-3](security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- The Hub's own working files (queue, mirror, timesheet database) stay **local** on the Hub PC, under `C:\ProgramData\Chicago BiFold Access Hub`. Never put them on the share.
- Back up the share's database (`deploy\backup.ps1` or the server's backup).

## 5. Verify from any PC

```powershell
# worker / warehouse PC (web app only)
.\deploy\network-check.ps1 -HubUrl http://192.168.1.50:8000

# office PC that also uses Access directly
.\deploy\network-check.ps1 -HubUrl http://192.168.1.50:8000 -DatabasePath \\HUBPC\Database\DBMS_be.accdb
```

It reports reachability, the Hub's `/health` (including whether the **service account** can open the database and create its lock file), the pages a worker PC uses, folder rights, and, on the Hub PC, the service account, start mode, network profile and sleep setting. It changes nothing.

`GET /health` now reports `access.path_kind` (`local` / `unc` / `mapped_drive`), `access.can_open`, `access.folder_writable` and `access.error`; status is `degraded` when the file exists but the service cannot open it.

## 6. Outbound email network requirements

When outbound email alerting is enabled:
- **Outbound TCP 587 (STARTTLS)** or **TCP 465 (SSL/TLS)** must be permitted by the Hub PC's Windows Firewall and gateway router to your mail provider (e.g., `smtp.office365.com`, `smtp.gmail.com`, or your corporate relay).
- **Avoid port 25:** Most commercial and residential ISPs block outbound port 25 to prevent spam. Use port 587 or 465.
- **SPF and DKIM Alignment:**
  - If sending as `hub@chicagobifold.com`, ensure the IP or provider's SPF include is listed in the organization's DNS SPF record (`v=spf1 include:... ~all`).
  - Configure DKIM signing on your email tenant so alert and notification emails do not land in spam or junk folders.
  - Use a dedicated service account or application-specific password rather than a personal user login.

## 7. Outbound web access for the customer follow-up page

If the hosted follow-up page is used ([ADR-0014](architecture/adr/0014-hosted-follow-up-page-with-outbound-pull.md)), the Hub PC must be able to reach the page over **outbound TCP 443** (`*.netlify.app` or the company's own domain), about once a minute. No inbound rule is needed and the Hub PC is never reachable from the internet. If a proxy or content filter is in the way, answers simply wait on the hosted page until it is reachable. See [Integrations](architecture/INTEGRATIONS-AND-DEPENDENCIES.md).

## Troubleshooting

| Symptom | Cause |
|---|---|
| Other PCs cannot open `http://<hub-ip>:8000` | Hub PC asleep, service stopped, firewall rule missing, or the PC is on a Public network profile |
| `/health` degraded, `can_open: false` | The service account lacks rights on the share/file, or someone has the database open exclusively |
| `folder_writable: false` | The account has rights on the file but not Modify on the **folder**: fix with `share-database.ps1` or the folder's Security tab |
| Transactions pile up as `pending` | Access unreachable or locked for a long time (the dashboard shows which); they sync on their own once it clears |
| Works for you, not as a service | A mapped drive letter in `ACCESS_DB_PATH`: use the UNC path |
| Email test fails with timeout | Outbound port 587 / 465 blocked on Hub PC firewall or router; or incorrect SMTP hostname |
| Email test fails with auth error | Incorrect SMTP username/password, or provider requires an App Password / 2FA exception |
| Customers answered but nothing changed in the Hub | The Hub cannot reach the follow-up page (outbound 443 blocked), or `FOLLOWUP_PULL_KEY` / `FOLLOWUP_SECRET` differ between the Hub and Netlify — check the *Customer follow-up page* status on the Users tab |
