# Chicago BiFold Access Hub — install guide

You received **one file**: `AccessHub-Setup-1.2.0.exe`. It contains everything
(the Hub, its Python runtime, the worker app, the Windows service manager, and
the Access database driver). Nothing else needs to be downloaded or installed
by hand.

---

## Before you start (5 minutes)

1. **Pick the Hub PC.** One always-on Windows 10/11 (64-bit) PC on the office
   network that can reach the Access database (e.g. `\\server\Database\DBMS_be.accdb`
   or a mapped drive like `Z:\Database\DBMS_be.accdb`).
2. **Reserve its IP** on the router (static or DHCP reservation). Every phone
   points at this address; if it changes, phones must be re-onboarded.
3. Have ready:
   - The **path to `DBMS_be.accdb`**.
   - A **dashboard admin password** you choose.
   - **If the database is on a network share:** a Windows account (e.g.
     `DOMAIN\hubservice`) and password that can **read/write** that share.

---

## Install

```mermaid
flowchart LR
    P[Prepare<br/>5 min] --> I[Install<br/>wizard] --> V[Verify<br/>2 min] --> U[Share URL<br/>with staff]
    V -. problem .-> T[Troubleshooting below]
```

1. Double-click **`AccessHub-Setup-1.2.0.exe`** → click **Yes** on the Windows
   security prompt.
2. **Welcome** → **Next**.
3. **System readiness check** — every line should read `[ OK ]`. If anything
   shows `[FAIL]`, fix it and run Setup again (Setup will not continue with a
   failing check).
4. **Next → Install.**
5. **First-time setup** window:
   - **Access database** — Browse to / type the `.accdb` path. A mapped drive
     is automatically converted to its `\\server\share\...` form.
   - **Dashboard admin password** — set and confirm (min 6 characters).
   - **Network share login** — *only if the DB is on a share:* enter the account
     + password from the prerequisites. Leave blank for a local database.
   - **Worker app address** — pre-filled with this PC's network address; change
     it only if you reserved a specific IP/hostname.
   - **Save and continue.**
   - **Database upgrade** — if the database has not been prepared for the Hub yet,
     Setup says so and offers a one-time upgrade. Close Access on every PC and
     click **Yes**. A backup is made first (next to the database) and restored
     automatically if anything goes wrong. A database that is already prepared
     shows nothing here.
6. Setup registers the Windows service, opens the firewall, starts the Hub, and
   opens the dashboard. If anything is wrong (e.g. the database can't be
   reached), a message says so on screen.

---

## Verify (2 minutes)

1. On the Hub PC the dashboard opens at `http://localhost:8000/dashboard`. Sign in
   with the username **Sunil** and the dashboard password you chose in setup. The
   health panel should be green.
2. From **another device on the same Wi-Fi**, open the dashboard's **Add a
   worker device** panel and scan the QR (or type the worker app address). The
   worker app should load. Use the browser's **Add to Home Screen**.

---

## If something is not right

| Symptom | Fix |
|---|---|
| Dashboard shows **Access: unreachable** | The service can't open the database. Re-run **Access Hub Setup** from the Start menu; for a share, check the **network share login** and use the `\\server\share\...` path. |
| Phone says **"site can't be reached"** | Phone must be on the **same Wi-Fi/subnet** as the Hub PC. Confirm the **Worker app address** on the dashboard is the PC's reserved IP (edit + Save it right on the dashboard). |
| The worker app says **"Could not write to Access"** when saving a PIN, or timesheet hours do not reach Access | The database has not been upgraded. Close Access on every PC, then **Start menu → Chicago BiFold Access Hub → Upgrade Access database** (choose Apply). |
| Readiness check shows a driver `[FAIL]` | The Access driver is missing and wasn't bundled — contact the developer for a build with the driver included. |

The Hub keeps its data under `C:\ProgramData\Chicago BiFold Access Hub\`
(queue, logs, config). Uninstalling from **Settings → Apps** removes the
program but keeps that data folder, so a reinstall does not lose the queue.

Send `…\logs\hub.log` and a screenshot of the dashboard if you need help.
