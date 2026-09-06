# Access Hub — install guide

This package installs the **Access Hub**: one Windows PC on your office LAN that
holds a durable queue of shop-floor transactions and is the only thing that
reads and writes `DBMS_be.accdb`. Phones and tablets open the worker app from
that same PC over Wi-Fi — no app store, no internet dependency once installed.

Day-to-day operation is covered in [`docs/RUNBOOK.md`](docs/RUNBOOK.md).
Read that after the install; it has the playbooks for a stuck queue, a
forgotten PIN, a reboot, and restoring from backup.

---

## 1. Pick the Hub PC

- Always on, on the office LAN, and able to reach the Access database share
  (typically `Z:\Database\DBMS_be.accdb`).
- Give it a **static or DHCP-reserved IP** on the router *before* installing.
  The onboarding QR code and every phone that installs the app point at this
  address; if it changes, every device has to be re-onboarded.
- The Hub PC needs **internet access for the install only** (to download Python
  packages). After that it runs entirely on the LAN.

## 2. Install the three prerequisites

The installer checks for these and refuses to continue without them. It does
not install them for you.

| Prerequisite | Where |
|---|---|
| **64-bit Python 3.10 or newer** — tick "Add python.exe to PATH" in the installer | https://www.python.org/downloads/windows/ |
| **Microsoft Access Database Engine 2016 Redistributable (x64)** | https://www.microsoft.com/en-us/download/details.aspx?id=54920 |
| **NSSM** — already bundled at `deploy\vendor\nssm.exe` | nothing to do |

If 32-bit Microsoft Office is installed on that PC, the Access engine installer
will refuse the normal run. Install it from a Command Prompt instead:

```
AccessDatabaseEngine_X64.exe /quiet
```

## 3. Run the installer

1. Unzip this folder somewhere permanent — e.g. `C:\ChicagoAccessHub`.
   Do **not** run it from inside the .zip or from a Downloads folder you'll
   later clear; the Windows service will point at wherever you put it.
2. Open PowerShell **as Administrator** (Start → right-click Windows PowerShell
   → "Run as administrator"). Registering the service requires this.
3. Run:

   ```
   cd C:\ChicagoAccessHub
   powershell -ExecutionPolicy Bypass -File deploy\install.ps1
   ```

The installer will:

- run a preflight check on the three prerequisites above;
- create a private Python environment (`.venv`) and install dependencies;
- prompt you for four values (below);
- register and start the `ChicagoAccessHub` Windows service, set to start
  automatically on boot and restart itself on failure;
- wait for the Hub to report healthy, then print the URLs.

### What it asks for

| Prompt | What to enter |
|---|---|
| **Dashboard password** | A new password of your choosing. It protects the operations console, where queued transactions can be retried, edited or discarded. Anyone on the LAN can reach the console, so treat this like an admin password. Typing is hidden. |
| **Full path to the Access .accdb** | e.g. `Z:\Database\DBMS_be.accdb`. The installer verifies the path is reachable and stops if it is not. |
| **Part-image folder** | Press Enter for the default `Z:\Database\Part Images`. |
| **Public app URL** | Press Enter to accept the LAN address the installer detected. Type one only if you want a reserved hostname or a different IP. |
| **Service account** *(only asked if the database is on a network share)* | See below. |

These are written to `deploy\hub.local.bat`, which is **not** in this package
and should never be copied or emailed — it holds the dashboard password.

### If your database is on a mapped drive (`Z:\...`)

This is the one thing that most often goes wrong, so the installer handles it
explicitly. A drive letter like `Z:` is a **per-user** mapping. A Windows
service does not have it, so a service pointed at `Z:\Database\DBMS_be.accdb`
cannot open the file even though the same path works perfectly in your own
Explorer window.

The installer therefore:

1. **Rewrites the path to its UNC form** — `Z:\Database\DBMS_be.accdb` becomes
   `\\yourserver\Database\DBMS_be.accdb` — and verifies the UNC form is
   reachable before accepting it.
2. **Asks for a service account.** A UNC path also needs an identity the file
   server will accept. Enter a domain or local account that has read/write on
   that share (e.g. `CONTOSO\hubservice`) and its password. The installer grants
   that account the "Log on as a service" right for you.

Leaving the account blank keeps the default `LocalSystem`, which reaches the
network as the *computer* account — correct only if your file server grants
access to the machine itself. If you leave it blank and the Hub does not come
up, re-run with `-Reconfigure` and supply an account.

A database on a **local** disk (`C:\` or `D:\`) needs none of this; the
installer skips both steps.

Re-running `install.ps1` at any time is safe: it updates dependencies and
restarts the service. Add `-Reconfigure` to change the answers above, or
`-CheckOnly` to run just the preflight and change nothing.

The installer also opens **TCP 8000 inbound** on the Windows firewall for the
Domain and Private network profiles. Without that rule the Hub answers on the
PC itself but every phone times out, so if your security policy manages
firewall rules centrally, allow that port before you start.

## 4. Verify

The installer finishes by checking the Hub twice: on the PC itself, and again
over the LAN address the phones will use. Both must pass — a green local check
with a failed LAN check means a firewall rule or a network profile set to
"Public" is blocking the shop floor.

Then open `http://<hub-ip>:8000/dashboard` from a different PC on the LAN, log
in with the dashboard password, and confirm the health panel is green:
`0 pending`, `0 needs review`, and a recent mirror refresh time.

If the service starts but health never goes green, the two logs to read are
`access-hub\logs\service-err.log` and `access-hub\logs\hub.log`.

## 5. Onboard the worker phones

On each phone, on the same Wi-Fi:

1. Open the dashboard's **"Add a worker device"** panel and show the QR code —
   or just type `http://<hub-ip>:8000/` into the phone's browser.
2. In the browser menu, choose **Add to Home Screen**.

The app then opens like a native app. Transactions submitted with Wi-Fi off are
held in the device's outbox and sent when it reconnects.

## 6. Schedule the nightly backup

`deploy\backup.ps1` snapshots the Hub's own state — the pending queue, the read
mirror and the logs — to `D:\HubBackups` and prunes snapshots older than 30
days. It does **not** back up the Access database itself; that lives on your
file server and is covered by whatever backs that server up.

Schedule it once, from an elevated prompt:

```
schtasks /create /tn "AccessHubBackup" /sc daily /st 02:00 /ru SYSTEM /tr "powershell -ExecutionPolicy Bypass -File C:\ChicagoAccessHub\deploy\backup.ps1"
```

---

## Before you go live — please read

- **The worker app's login runs against the `T_AppUsers` table** in the Access
  database. Before the first shop-floor user logs in, confirm with us that the
  one-time user-table migration has been applied to your live database, and
  that the people who need the app are listed there. New users and PIN resets
  are done from the dashboard under **App users**, not from the phone.
- **Login currently requires the phone to reach the Hub.** Submitting work
  offline is fully supported — the outbox holds it — but the initial sign-in is
  not yet cached on the device.
- **Only one Hub, and only one copy of it.** The Hub is the single writer to
  Access. Do not install this package on a second PC pointed at the same
  database.
- **The operations console is powerful.** It can retry, edit and discard queued
  transactions before they reach Access. Give the dashboard password only to
  people who should be able to do that.

Questions, or anything in section 4 not going green: send us
`access-hub\logs\hub.log` and a screenshot of the dashboard.
