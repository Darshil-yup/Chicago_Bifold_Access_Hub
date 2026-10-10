# Chicago BiFold Access Hub — install guide

You received **one file**: `AccessHub-Setup-1.6.1.exe`. It contains everything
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

1. Double-click **`AccessHub-Setup-1.6.1.exe`** → click **Yes** on the Windows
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

## Set up email alerts (optional, 5 minutes)

The Hub can email the right person when something needs attention: a PIN reset
request, a timesheet change request (and its decision), a transaction that needs
review, and when the Hub loses or regains its connection to Access.

1. In the dashboard open the **Email** tab.
2. Under **Mail server** enter the details of a mailbox the Hub may send from
   (a dedicated address such as `notifications@yourdomain.com` is best):
   mail server name, port **465** (or **587** with STARTTLS), the full mailbox
   address as the username, its password, and the same address as **From**.
   Click **Save settings**.
3. Enter your own address under **Send a test email to**, click **Send test
   email** and confirm it arrives. The page shows the exact reason if it fails.
4. Under **Who gets which alert** type the address(es) for each alert (separate
   several with commas) and click that row's **Save**. An alert with no address
   is never sent.
5. Tick **Send email alerts** and **Save settings**. Leave **Send everything to**
   (test mode) empty; while it is filled in, every alert goes only to that one address.

The Hub PC must be able to reach the mail server on the port you chose. If
email is down, nothing else is affected: punches, sync and logins carry on and
undelivered alerts are retried and listed under **Delivery log**.

---

## Quotes and customer follow-up emails (optional)

The **Quotes** page in the dashboard lists the quotes (inquiries) held in Access, with search and
filters. For quotes in the **Quote Submitted** status the Hub can send the customer polite follow-up
emails on a schedule you choose, with answer buttons ("Quote needs to be revised", "Please do not
follow up again", and so on). The customer answers on a small hosted web page, and the Hub collects
the answers itself about once a minute. **The Hub PC is never opened to the internet.** When a quote
moves out of *Quote Submitted* in Access (for example to *Project Lost* or *No Response*) its
reminders stop by themselves.

Nothing is sent to customers until this is set up. Follow **`GO-LIVE-CHECKLIST.md`** (included with
this installer), which walks through it in order and starts in **test mode**, so every email goes
only to one internal address until you switch it off.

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

## Approve requests from away from the office (optional)

Alert emails contain **Approve / Decline** links. By default they open the Hub's
office address, which only works on the office network. To approve from anywhere
(for example from another city), put the Hub PC and the administrator's PC or phone
on the same free **Tailscale** network (tailscale.com), then in the dashboard set
**Admin email link address** to the Hub's Tailscale address, e.g. `http://100.x.y.z:8000`,
and click **Save email link address**. Warehouse devices do not need Tailscale.
In Tailscale, turn on *Run unattended* for the Hub PC and *Disable key expiry* for it.

## Shortcuts with the company logo

The installer puts the dashboard shortcut (with the logo) on the desktop. For a
worker PC, open the Hub address in Chrome or Edge, go to `/timesheet`, and choose
**Create shortcut** (or **Install**). On a phone, use **Add to Home Screen**.
