# Access Hub — Business & Risk Analysis

Assessed 2026-09-06 against the running system, not just the code. Numbers
below come from live probes, a copy of the production database, and a
deliberate outage test.

---


![Transaction lifecycle](images/offline-sync.svg)

## 1. The verdict in one page

You have built something genuinely good. The core design decision — *put one
gatekeeper in front of Access, let it own a durable queue, and let the app read
from a fast local mirror* — is the right architecture for this problem, and it
is implemented carefully. 2,894 transactions have gone through it with 0
currently parked.

The risk is not in the design. It is that **the whole business now depends on
one Python process on one office PC**, and until today that process had a
failure mode where it stayed up, kept answering, kept reporting itself healthy,
and quietly stopped recording work.

| | |
|---|---|
| **Architecture** | Sound. The queue and mirror are the right abstractions. |
| **Correctness of the write path** | Strong. Verified per-column against real Access. |
| **Resilience to Access being slow or locked** | Good. Designed for it. |
| **Resilience to the *Hub itself* faltering** | **This is the weak point.** |
| **Observability** | Was misleading; now honest (fixed today). |
| **Load headroom** | Adequate but unproven at real scale on the real share. |

---

## 2. Module-by-module

### Excellent — these are assets, protect them

**The durable queue (`pending_transactions` + status lifecycle)**
The best thing in the system. Every submission lands in SQLite before anything
else happens, so a transaction is never lost between the worker pressing submit
and Access accepting it. The lifecycle — `pending → synced`, or parked as
`needs_review`, or soft-`discarded` — is exactly right: a poisoned row is
isolated in one cycle and never blocks the ones behind it. `client_txn_id`
gives true idempotency, which is what kills the duplicate-submission class of
bug outright. `attempts` and `last_error` mean you can always answer "why did
this not go in?"

*Business value:* this is what lets you tell a customer their part count is
accurate. Nothing silently disappears.

**The read mirror (SQLite/WAL, 1,532 parts / 256 projects)**
Decouples the app entirely from Access for reads. Parts and projects come back
in **under 10 ms** from local SQLite instead of a network round-trip to a
shared `.accdb`. It also means the app keeps working while Access is locked by
someone in the desktop application.

*Business value:* the app feels instant, and one person opening the database in
Access no longer slows the shop floor down.

**The operations console**
The owner can fix bad data — wrong project number, unknown part — from a
browser and requeue it, without opening Access and without calling anyone. Sync
history with per-run drill-down means you can answer "what went in at 2pm?"

*Business value:* removes you as the bottleneck for routine data problems.

### Solid and useful

| Module | Note |
|---|---|
| Auto-sync daemon | Drains the queue every 10s unattended. Now survives Access outages (see §3). |
| Part images | ETag + on-disk cache + negative cache; 698 images served from the share. |
| Dashboard auth | HMAC session cookie, IP allowlist, no new dependencies. |
| Hub-owned login + user admin | New. One user directory (`T_AppUsers`), so a person who can log in also resolves on sync. Admin can add users and reset PINs from the console. |
| Today-count tiles | New. These previously showed a hard zero for every user — the endpoints never existed on the old server. |
| Queue retention tool | New. The table had grown to 3,069 rows in three weeks with no pruning. |

### Fragile — these will bite

**1. The Hub PC is a single point of failure.**
One process, `--workers 1` (correct — more workers would duplicate the sync
loops), one machine. No standby. If that PC dies at 9am you are down until
someone physically attends to it.

**2. Access is a file, not a database server.**
Everything ultimately serialises through one `.accdb` on a share. A single
user opening it exclusively in the Access desktop app blocks all writes. The
system handles this correctly — writes queue up and drain later — but it is a
hard ceiling you cannot engineer around while Access is the system of record.

**3. A second write path bypasses the queue.**
`POST /api/inventory/update_row` (the "View Past Inventory" editor) writes
straight to `T_InventoryLog`. It gets none of the queue's guarantees: if Access
is locked the edit just fails, with no retry and no parking. Low volume, so low
risk today — but it is an exception to the one-write-path rule the whole design
rests on.

**4. The stress and load suites cannot be trusted.**
3 of them fail, and not because the system is broken — they leak marker rows
between runs and then assert on the totals (`assert 120 == 20`). One run
against a database copy left **984 rows in Access**. They must never be pointed
at the live file, and until they are made hermetic they give no signal.

---

## 3. What actually breaks under stress

### The one that nearly cost you real money — found and fixed today

`get_connection()` called `sys.exit(1)` whenever Access was unreachable.
`sys.exit` raises `SystemExit`, which is *not* caught by `except Exception` —
and that is exactly what the auto-sync and mirror-refresh loops were catching.

**Reproduced end to end.** One pending row, the `.accdb` renamed away for 18
seconds, then restored:

| | Before the fix | After the fix |
|---|---|---|
| During the outage | sync thread **dies permanently** | logs one warning per tick, keeps running |
| `/health` says | `status: ok`, `auto_sync.enabled: true` | `status: degraded`, `worker_alive: true` |
| After the share returns | **row stuck pending forever** | drains on its own, no restart |

A manual "Sync now" still worked throughout, which proves the database was
fine and only the background thread was gone. **A momentary network hiccup
stopped all recording of work, permanently and silently, while every dashboard
and health check said the system was healthy.** You would have discovered it
whenever someone noticed the numbers were wrong — days later.

Fixed: the connection helper now raises a normal exception, both loops catch
`BaseException`, and `/health` reports whether the workers are actually alive
rather than what the settings row says. 10 regression tests, including one that
drives the real loop with a helper raising `SystemExit`.

### Performance ceiling

Measured against a **local copy** of the production database (the real one is
on a network share, so treat these as best case):

| Operation | Cost |
|---|---|
| `/health`, dashboard data, today-counts | **< 10 ms** (SQLite only) |
| `/api/parts`, `/api/projects` | **< 10 ms** (mirror) |
| Anything touching Access (login, employee list) | **~350 ms**, new ODBC connection each time |

Concurrent load on the Access-backed path — what happens at shift change when
everyone opens the login screen at once:

| Devices | p95 latency | Errors |
|---|---|---|
| 1 | 0.32 s | 0 |
| 10 | 0.50 s | 0 |
| 25 | 0.74 s | 0 |
| 40 | **1.10 s** | 0 |

It holds — degrades gracefully, nothing fails. But there is **no connection
pooling**; every Access operation opens a fresh ODBC connection. On the real
network share expect meaningfully worse, and this is the number to re-measure
on the actual Hub PC before go-live.

**The good news:** the endpoints workers hit constantly (parts, projects, queue
submission) never touch Access at all. Only login and the employee list do.

### Still unproven

- **A real 40-device load run.** Phase 5's own exit criterion. Never done.
- **The device round trip.** Turn Wi-Fi off, submit, turn it on, confirm
  exactly one row lands. Phase 2's exit criterion. Never done on a real device.
- **Access under genuine multi-user desktop load** — several people in the
  Access app while the Hub writes.

---

## 4. On offline: you are right, but not for the reason you think

Your read is that network failure is rare, so the offline system matters less.
**The conclusion is correct and the reasoning is worth correcting**, because
the corrected version changes what you should keep.

The device outbox is not really protecting you from the network. It is
protecting you from **the Hub** — and the Hub is a single Python process on a
single PC that, as of this morning, could stop working while still appearing
healthy. Your LAN is reliable. The thing at the end of it is one process.

Concretely, when the Hub is unavailable the app currently:
- keeps showing parts and projects from a **4-hour AsyncStorage cache**;
- keeps accepting submissions into the outbox and flushes them on reconnect;
- **cannot log anyone in**, because login now goes to the Hub.

So the practical envelope is: **a Hub outage under 4 hours is invisible to
anyone already signed in.** That is a genuinely strong position, and it comes
from the outbox and the cache, not from the network.

**What this means for priorities:**

- **Offline login: drop it.** Agreed, and for a clean reason — it only helps
  someone who is both signed out *and* cut off, which is rare on top of rare.
  It was the last thing blocking cutover, and it carried a real cost (a crypto
  dependency and a native rebuild, storing a PIN verifier on the device). That
  cost is no longer worth paying. **This unblocks the cutover.**
- **Keep the outbox.** It is cheap, already built, and it is your insurance
  against the Hub, not the network.
- **Keep the 4-hour master-data cache**, and consider extending it. It costs
  nothing and it is what makes a Hub restart a non-event.
- **Spend the saved effort on Hub reliability instead** — monitoring, the load
  test, and a documented restart path. That is where the actual risk is.

---

## 5. Risk register

| # | Risk | Likelihood | Impact | Status |
|---|---|---|---|---|
| 1 | Sync stops silently; work not recorded | was **high** | **Severe** — undetected data loss | **Fixed today**, regression-tested |
| 2 | Hub PC fails | Medium | High — shop floor degraded after 4h cache expires | Open — no standby, no alerting |
| 3 | Nobody watching `/health` | **High** | High — turns any fault into a late discovery | Open — nothing polls it |
| 4 | Access locked exclusively by a desktop user | Medium | Low — writes queue and drain | Handled by design |
| 5 | Load at shift change on the real share | Unknown | Medium | **Unproven** — never tested at 40 devices |
| 6 | `update_row` write fails with no retry | Low | Low | Open |
| 7 | Console open with no password | Medium | High — anyone on the LAN can discard transactions | Open — launcher now refuses to start unprotected |
| 8 | Queue grows unbounded | High | Low — console slows | Tool added; **not scheduled** |

---

## 6. What I would do, in order

**Before cutover**
1. **Point something at `/health`.** Risk #3 is the multiplier on every other
   risk — it is what turns a fault into a late discovery. Even a scheduled task
   that emails when `status != "ok"` is enough. This is the highest
   value-per-hour item on the list.
2. **Run the 40-device load test on the actual Hub PC against the real share.**
   The numbers above are best case; you need the real ones.
3. **One supervised device round trip** — Wi-Fi off, submit, on, confirm one row.
4. Set `DASHBOARD_PASSWORD`, static IP, install as a service, schedule backups.
5. Apply the `T_AppUsers` migration and switch login to the Hub.

**Shortly after**
6. Schedule the queue retention tool quarterly.
7. Route `update_row` through the queue, or document it as a deliberate exception.
8. Make the stress suites hermetic, or delete them — a failing suite nobody
   trusts is worse than no suite.

**Deliberately not doing**
- Offline login (see §4).
- A second Hub / failover. Not worth the complexity at this scale; a documented
  15-minute rebuild path plus backups is the better trade.
