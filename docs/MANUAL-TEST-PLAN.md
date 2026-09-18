# Manual Test Plan — Access Hub

Everything is now served by the Hub; the Render/Google-Sheets backend is no
longer called by the app. Work through this before the shipping discussion.

**Test against a copy, not the live database**, until the last section.

```
set ACCESS_DB_PATH=D:\HubDevDB\DBMS_be_dev.accdb
```

Refresh that copy from live first if the schema has changed:
`Copy-Item "Z:\Database\DBMS_be.accdb" "D:\HubDevDB\DBMS_be_dev.accdb" -Force`

---

## 0. Prerequisites

| Step | Command / action |
|---|---|
| Apply the user migration | `python tools/migrate_app_users.py --apply` (dry-run first) |
| Set a dashboard password | edit `deploy/run-hub.bat` — it refuses to start on the placeholder |
| Start the Hub | `deploy\run-hub.bat` |
| Point the app at it | `EXPO_PUBLIC_HUB_URL` in `inventory/frontend/.env`, then reload |

Confirm before anything else:

```
curl http://<hub>:8000/health
```

Expect `status: ok`, `access.reachable: true`, and **`auto_sync.worker_alive: true`**.
That last field only exists in the new build — if it is missing you are still
running the old process.

---

## 1. The four transactions (the core of it)

For each: submit from the app, then confirm the row reached Access.

| # | Transaction | Check in the app | Check in Access |
|---|---|---|---|
| 1.1 | **Requisition** | submits, "N pending" pill clears | `T_MTODocs` row, `Doc_Status = Closed`, `Pulled_Qty = Requested_Qty` |
| 1.2 | **MTO** | submits | `T_MTODocs` row, `Doc_Status = Open`, `Pulled_Qty = 0` (or what you typed) |
| 1.3 | **Receiving** | submits | `T_PurchasingDocs` + `T_PurchaseDocDetails` rows |
| 1.4 | **Inventory count** | submits | `T_InventoryLog` row with the right location |

For each, also confirm on the dashboard: the row appears, then flips to
**synced** within the auto-sync interval, and the correct **today-count tile**
increments on the app home screen.

### Multi-item
1.5 Submit one transaction with **3+ different parts** — one header, three
detail rows in Access, quantities matched to the right parts.

### Bad data → needs_review
1.6 Submit with a **project number that does not exist**. Expect: accepted by
the app, parked as `needs_review` on the dashboard with `unresolved_fields`,
**not** written to Access, and it does **not** block the rows behind it.

1.7 On that parked row use **Edit** → fix the project → save. It requeues as
pending and syncs.

1.8 Park another and use **Discard**. It stays visible, never syncs.

---

## 2. Login and users *(new — all of this used to run on Render)*

| # | Test | Expected |
|---|---|---|
| 2.1 | Log in with a correct PIN | signed in; app shows your name |
| 2.2 | Wrong PIN | "Incorrect name or PIN" |
| 2.3 | A name that does not exist | **identical** message to 2.2 (no employee-list leak) |
| 2.4 | Five wrong PINs in a row | "Too many attempts", says how long; **the correct PIN is also refused** while locked |
| 2.5 | Wait out the lockout | login works again |
| 2.6 | Change PIN | succeeds; old PIN rejected, new PIN works |
| 2.7 | Change PIN with the wrong current PIN | rejected |
| 2.8 | First login for a user whose PIN predates the Hub | works, and `T_AppUsers.PinHash` is rewritten to `pbkdf2_sha256$...` |

**Admin (dashboard → App users):**

| # | Test | Expected |
|---|---|---|
| 2.9 | Add a user with a 4-digit PIN | appears in the list, "PIN set" |
| 2.10 | Log in on a device as that new user | works |
| 2.11 | Submit a transaction as them | syncs cleanly — **not** `needs_review` (this is the whole point of one directory) |
| 2.12 | Add a duplicate name (any case) | rejected |
| 2.13 | Reset a PIN | new PIN works, old fails, **any lockout is cleared** |
| 2.14 | Open `/api/admin/users` signed out | 401 |

---

## 3. Project part picker *(new — this was returning empty lists)*

| # | Test | Expected |
|---|---|---|
| 3.1 | Open MTO → pick a project with history → "load parts" | list is **populated** (it returned 0 from Render) |
| 3.2 | Same on Receiving and Requisition | populated, quantities suit the screen |
| 3.3 | Submit an MTO, reopen the picker for that project | your part is listed with the quantity you just entered |
| 3.4 | A project with no history | empty list, no error |

---

## 4. Reads

| # | Test | Expected |
|---|---|---|
| 4.1 | Part picker | ~1,466 parts, searchable |
| 4.2 | Part thumbnails | images appear after selecting a part |
| 4.3 | Project dropdown | 23 active by default; toggle shows all 256 |
| 4.4 | View Past Inventory → pick a date | shows real Access rows |
| 4.5 | Edit a row there | change persists in `T_InventoryLog` |
| 4.6 | Home screen tiles | non-zero after today's submissions |

---

## 5. The operations console

| # | Test | Expected |
|---|---|---|
| 5.1 | Log in / out | password required; logout returns to login |
| 5.2 | Status band | reads *Operational*; shows *Needs attention* when a row is parked |
| 5.3 | Filter chips + search | filter correctly, counts match |
| 5.4 | Sync now | drains pending immediately |
| 5.5 | Auto-sync toggle + interval | saves instantly; takes effect within ~1s **without a restart** |
| 5.6 | Recent sync runs | expand a run → shows the transactions and their Access IDs |
| 5.7 | Connected workers | shows who has submitted recently |
| 5.8 | Logo + favicon | wordmark renders (not the text fallback), tab icon set |
| 5.9 | On a phone browser | everything stacks and stays usable |

---

## 6. Failure handling — the ones that matter

| # | Test | Expected |
|---|---|---|
| 6.1 | **Open the .accdb exclusively** in Access, then submit | app accepts; row stays pending; `/health` shows `access.locked: true`; it drains once you close Access |
| 6.2 | **Stop the Hub**, submit from the app | app queues locally ("N pending"); no data lost |
| 6.3 | Start the Hub again | outbox flushes automatically; **exactly one** row per submission |
| 6.4 | **Submit the same transaction twice** (double-tap) | one row in Access, not two |
| 6.5 | **Disconnect the Z: share** for ~30s with work pending, then reconnect | `/health` goes `degraded`; **queue drains on its own afterwards, no restart** — this failed permanently and silently before today |
| 6.6 | Kill the Hub mid-sync | on restart, no orphaned or duplicated Access rows |
| 6.7 | Hub down for 10 minutes, app already open | parts/projects still load from the 4-hour cache |

---

## 7. Load

| # | Test | Expected |
|---|---|---|
| 7.1 | `python tools/loadtest.py --url http://<hub>:8000 --devices 40` | run **on the Hub PC against the real share**; watch p95 and errors |
| 7.2 | Several people in the Access desktop app while the Hub syncs | no lost writes; retries visible in the log |

Measured on a local copy for reference (the real share will be slower):
1 device 0.32s → 10: 0.50s → 25: 0.74s → **40: 1.10s**, zero errors.

---

## 8. Only after the above passes — go live

1. Repeat §1 and §2 against the **live** database with one throwaway transaction each, and delete them.
2. Apply the migration to live: `python tools/migrate_app_users.py --apply`.
3. Confirm `LEGACY_PIN_SECRET` matches the old Render `PIN_SECRET`, or existing users cannot log in.
4. Install as a service, static IP, schedule `deploy/backup.ps1`.
5. Point something at `/health` — see the analysis; this is the highest-value item left.
6. **Then** shut Render down and delete `inventory/backend`.

---

## Deployment & worker onboarding

Run on a staging Windows PC against a **copy** of a client `.accdb` (never the
live `Z:\` file).

| # | Step | Expected |
|---|---|---|
| D1 | `deploy\install.ps1 -CheckOnly` with Python missing from PATH | Preflight prints `[FAIL] Python not on PATH`, links python.org, exits 1 |
| D2 | `deploy\install.ps1 -CheckOnly` with all prereqs present | All `[ ok ]`, exits 0, no changes made |
| D3 | `deploy\install.ps1` full run | `.venv` created, deps installed, `hub.local.bat` written, service `ChicagoAccessHub` registered + started, `/health` reported healthy, app + console URLs printed |
| D4 | Re-run `deploy\install.ps1` | `hub.local.bat` left untouched, deps re-checked, service stopped + updated + restarted, no errors |
| D5 | `deploy\install.ps1 -Reconfigure` | Re-prompts for config, rewrites `hub.local.bat` |
| D6 | Browse `http://<hub-ip>:8000/` from a desktop | Worker app shell loads (not a redirect to `/dashboard`) |
| D7 | Browse `http://<hub-ip>:8000/dashboard` | Ops console loads; "Add a worker device" panel shows a QR and the app URL |
| D8 | Scan the QR from a phone on the same Wi-Fi | Phone opens the worker app; login screen appears |
| D9 | Phone browser → Add to Home Screen (over HTTPS) | Installs as a standalone app; launching the icon opens chrome-less |
| D10 | `deploy\build-web.ps1` on a dev machine, commit, `git pull` on the Hub, `nssm restart ChicagoAccessHub` | New bundle served; `/` reflects the rebuild |

---

## Notes while testing

- `access-hub/logs/hub.log` is the first place to look.
- `/health` is the fastest overall check.
- Anything parked in `needs_review` is a *finding*, not a failure — but note what caused it.

---

### Update module E2E (run on a clean Windows VM)

**Note:** Building the full installer and compiling the .iss requires **Inno Setup 6 on the build machine** — it is not part of the automated tests; the ISCC compile/full-installer smoke is verified there.

1. Install 1.0.0 via `AccessHub-Setup-1.0.0.exe`; confirm dashboard + PWA load.
2. Edit a visible string in `deploy/webroot`, pack `-Include webroot -Version 1.1.0 -MinVersion 1.0.0`, double-click the `.hubpkg`.
   - Expect: "Updated 1.0.0 -> 1.1.0", PWA shows the change, `VERSION` = 1.1.0.
3. Make a backend change, pack `-Include exe -Version 1.2.0 -MinVersion 1.1.0`, apply.
   - Expect: backend change live, service healthy, `VERSION` = 1.2.0.
4. Hand-craft a corrupt module (edit a payload file after packing), apply.
   - Expect: rejected before any change, Hub still healthy on 1.2.0.
5. Craft a module whose migration deliberately throws, apply.
   - Expect: auto-rollback message, Hub healthy on the prior version, `history.log` shows ROLLBACK.
