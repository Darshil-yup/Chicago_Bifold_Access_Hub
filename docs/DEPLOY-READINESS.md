# Deploy Readiness — Access Hub

Assessed 2026-09-05 on branch `refactor/access-gateway`.
Companion to `REFACTOR-PLAN.md` (what we set out to build) and `RUNBOOK.md`
(how to operate it). This file is the honest gap list.

**Verdict: not ready for an unattended production cutover.** The Hub core is
sound and already serving live data. What is missing is not Hub internals — it
is that the app still depends on the old Render/Sheets server for login, the
machine-side hardening in Phase 5 has not started, and the write path has never
been exercised end-to-end under supervision.

---


![Architecture](images/architecture.svg)

## What was actually verified

| Check | Result |
|---|---|
| Hermetic suite (`pytest`) | **110 passed / 20 deselected** |
| Read-only resolvers vs live `.accdb` (`-m access test_resolvers.py`) | **4 passed** |
| Live Hub `GET /health` | `ok` — 0 pending, 0 needs_review, 3021 synced, 48 discarded |
| Mirror freshness | 1532 parts / 256 projects; `/api/parts` → 1466, `/api/projects` → 23 |
| `expo lint` | **0 errors**, 53 warnings |
| `deploy/run-hub.bat` pre-flight | placeholder password → `[FATAL]`, exit 1, uvicorn never starts |
| Secrets hygiene | `.env` files gitignored; no credentials committed |

### Development database

Phase 0 asked for "a test DB that is not the live `Z:\` file" and never got
one. There is now a copy at **`D:\HubDevDB\DBMS_be_dev.accdb`** (outside the
repo). The auth migration and the end-to-end write tests were proven against
it. Refresh it from the live file whenever the schema changes:

```
Copy-Item "Z:\Database\DBMS_be.accdb" "D:\HubDevDB\DBMS_be_dev.accdb" -Force
```

```
set ACCESS_DB_PATH=D:\HubDevDB\DBMS_be_dev.accdb
pytest -m access
```

`test_auth_access_e2e.py` refuses to run when `ACCESS_DB_PATH` points at `Z:`
or at a file named `DBMS_be.accdb`.

### Not verified — needs a decision before running

These are the tests that would actually prove the system works, and none of
them have been run in this state:

- ~~`test_access_column_fill.py` (5), `test_sync_writer` access paths~~ — **now
  run against the dev copy: 19 passed under `-m access`.** The per-column write
  verification passes, so the Hub fills every Access column it is supposed to.
  Still must not be pointed at the live file.
- `test_integration_stress.py` (7), `test_load_concurrency.py` (4) — **3 of these
  fail**, and they are not regressions: `assert 120 == 20` is the documented
  marker-row leak, counting rows left by earlier runs. One run against the dev
  copy left **984 rows in Access** and 143 in the queue, cleaned up afterwards
  with the suite's own `run_cleanup()`. These need to be made pytest-native
  before they mean anything — and they must never point at the live database.
- The Phase 5 exit criterion "load test (40 devices) passes" — never run.
- The Phase 2 exit criterion "Wi-Fi off→on submit lands exactly one row" —
  never run on a real device. The offline outbox is code-complete and untested
  in the field.

---

## Blocking

### 1. Login still runs on the old Render/Sheets server — *mostly done*

Auth, change-PIN, the employee list and the four today-counts now run on the
Hub against `T_AppUsers`, and the frontend calls them (`1f4e272`, `84638b4`,
`cf544bd`, `1d7f3ff`). Verified end to end against a Hub pointed at a copy of
the production `.accdb`.

Remaining before the Render server can be switched off:

- [ ] **Apply the schema migration to the live database** — the one step left
      to switch auth over:

      ```
      cd access-hub && python tools/migrate_app_users.py --apply
      ```

      Proven on the copy: the `ALTER TABLE` works, is idempotent, and a real
      90-char PBKDF2 hash round-trips through `TEXT(255)`. A verified backup of
      the live file is at `D:\HubBackups\20260906-123028\DBMS_be.accdb`.
      Until it runs, the Hub falls back to the legacy `Password` column,
      `change-pin` returns a clear 503, and user creation returns 409 — all by
      design, so deploying the code first is safe.
- [ ] **Check `PIN_SECRET` on the Render server** and set `LEGACY_PIN_SECRET`
      on the Hub to match. It defaults to `chicago-bifold-default-secret`; if
      Render's differs, every un-migrated user is locked out at cutover.
- [ ] **Decide the offline-login mechanism.** The Hub returns a PBKDF2
      `offline` verifier, but the app has no `expo-crypto` and no secure
      storage, so it cannot check it on-device. Either add a crypto dependency
      (needs a native rebuild) or have the Hub emit a cheaper format. **Login is
      online-only until this is resolved** — which is the one gap left in the
      offline story.
- [ ] **Re-home `GET /api/projects/{n}/parts`.** The last legacy caller
      (`ProjectPartsViewer`). Needs a real Access-side aggregation of
      MTO / receiving / requisition per project; the Sheets version reads four
      worksheets and keeps the latest row per part.
- [ ] Then delete `inventory/backend`.

The original problem, for the record:
The plan's stated goal is to replace **both** Google Sheets and the Render
backend. It has not been met. The app still calls
`https://inventoryapp-hyoz.onrender.com` for:

| Frontend | Endpoint |
|---|---|
| `app/auth/login.tsx` | `POST /api/auth/login` |
| `app/auth/change-pin.tsx` | `POST /api/auth/change-pin` |
| `app/(tabs)/index.tsx` | `GET /api/{receiving,inventory,mto,requisition}/today-count` |
| `components/ProjectPartsViewer.tsx` | `GET /api/projects/{n}/parts` |

Consequences:
- **Nobody can log in if Render is asleep or the LAN has no internet.** For a
  product whose selling point is offline tolerance, the front door is online-only.
- Two user directories that must agree but are never reconciled: the app
  authenticates against a Google Sheet, while the Hub resolves `employee_name`
  against `T_AppUsers` (`resolvers.resolve_user_id`). A user who can log in but
  is absent from `T_AppUsers` produces `needs_review` rows on every submit.
- The Sheets dependency (`service_account.json`) survives the cutover.

Live directory today: `T_AppUsers` 10 rows, `T_AppLoginMap` 4 rows. The Sheet's
employee list is a third, separate set. **This needs a design decision, not a
port** — see "Open questions" below.

### 2. Phase 5 machine-side work — not started
From `REFACTOR-PLAN.md`, all still open: static / DHCP-reserved IP, install the
NSSM service, set a real `DASHBOARD_PASSWORD`, HTTPS reverse proxy, schedule
`backup.ps1`, real 40-device load run.

### 3. `inventory/backend` never retired
Phase 2 deferred it "to after cutover"; it is still load-bearing for everything
in §1. Until that is resolved you are deploying and operating **three** systems
(Hub, Render server, Google Sheet), and the "one write path" invariant that
justifies the whole refactor is only true for new transactions.

---

## Non-blocking, worth fixing

- **`POST /api/inventory/update_row` bypasses the queue.** `inventory_routes.py`
  writes straight to `T_InventoryLog`, so the "View Past Inventory" editor gets
  none of the durable-queue guarantees: if Access is locked the edit just fails,
  with no retry and no `needs_review` parking. Deliberate (it edits an existing
  row rather than appending), but it is a second write path and should either
  go through the queue or be documented as an admin-only exception with its own
  lock handling.
- **`access.locked: true`** on the live Hub right now. Someone or something
  holds the `.accdb` exclusively. Worth identifying before go-live — while it
  holds, no sync can write.
- **53 frontend lint warnings** (unused imports, `react-hooks/exhaustive-deps`).
  Errors are cleared so `expo lint` can gate merges; the warnings are noise that
  will hide a real one eventually.
- **No frontend tests at all.** The offline outbox — the most safety-critical
  client code, since it owns un-submitted work — has no automated coverage.
- **Stress/load suites are not pytest-native** and leak marker rows. Called out
  twice in the plan, still open.

## Fixed in this pass

| Fix | Commit |
|---|---|
| `POST /api/mirror/refresh` was unauthenticated (`TODO(Phase 4)` never done) — anyone on the LAN could force a burst of live-Access reads | `72346b9` |
| `run-hub.bat` had LF endings via `.gitattributes` `* eol=lf`; `cmd.exe` needs CRLF, so **the launcher never worked from a fresh checkout** | `9c1259c` |
| `run-hub.bat` pointed `PART_IMAGE_BASE_DIR` at the *document* root — every part thumbnail would have been blank in production | `9c1259c` |
| `run-hub.bat` would happily start with the placeholder password and a wide-open ops console; now refuses, and checks `ACCESS_DB_PATH` resolves | `9c1259c` |
| 2 blocking `expo lint` errors | `c6ef886` |
| Queue table grew forever (3,069 rows in 3 weeks, re-counted on a 4 s dashboard poll); added retention with `pending`/`needs_review` protected at any age | `cbab42a` |
| PINs were unsalted HMAC-SHA256 over one shared secret with a plaintext fallback — replaced with per-user-salted PBKDF2, legacy formats upgraded silently on next login | `1f4e272` |
| No limit on PIN guessing against a 10,000-entry keyspace — added lockout, including for names that do not exist | `1f4e272` |
| Login leaked the employee list (404 "not found" vs 401 "wrong PIN") — now identical responses | `84638b4` |
| Anyone could `POST /api/auth/register` and append themselves to the employee sheet — endpoint not carried over | `84638b4` |
| The four `today-count` endpoints the home screen calls **never existed** on the Sheets backend; `Promise.allSettled` + `?? 0` meant the tiles showed a hard zero for every user since launch | `cf544bd` |
| The app stored the user's PIN in plaintext in AsyncStorage | `1d7f3ff` |
| Change-PIN `POST`ed to a `PUT` route — every PIN change returned 405 | `1d7f3ff` |
| Login's 401/404 branches tested an axios error shape the fetch client never produced, so every failure showed one generic message | `1d7f3ff` |
| No way to add a user or reset a forgotten PIN once `register` was removed — added to the console, behind the dashboard login | `255d7f7` |

---

## Open questions (blocking the auth migration)

1. **Where do mobile PINs live?** `T_AppUsers.Password` is the *desktop Access*
   credential — reusing it makes a 4-digit shop-floor PIN equal to a desktop
   database password. A separate PIN column/table, or a Hub-side store?
2. **Which directory is authoritative** — the Sheet (current app users),
   `T_AppUsers` (10, what the Hub already resolves against), or
   `T_AppLoginMap` (4)? How do existing users migrate without being locked out
   on cutover day?
3. **Should login work offline?** Today it cannot. A cached credential would
   let a device with a full outbox keep working through a Hub or network
   outage — which is the entire point of the product — but it puts a verifier
   on the device.

---

## Suggested order

1. Decide the three questions above, then move auth + the 3 remaining read
   endpoints onto the Hub and delete `inventory/backend`.
2. Copy the `.accdb`, point a throwaway Hub at it, run the full write suite
   (`-m access`) and the 40-device load test against **that**.
3. One supervised real-device run: Wi-Fi off → submit → on → confirm exactly
   one Access row.
4. Phase 5 machine steps (service, static IP, password, backups, HTTPS).
5. Then cut over, keeping the Render server read-only for a grace period.
