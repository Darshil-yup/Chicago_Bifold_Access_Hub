# Monitoring and alerting

| | |
|---|---|
| **Status** | Current — verified against the code on 2026-11-20 (through `464b8c1`) |
| **Audience** | Operators, the maintainer |
| **Companion docs** | [Runbook](../RUNBOOK.md) · [Network setup](../NETWORK_SETUP.md) · [Backup and DR](BACKUP-AND-DISASTER-RECOVERY.md) |

---

## 1. The one thing to know first

**The Hub does not poll itself.** The "Hub degraded" and "Hub recovered" emails are decided inside the `GET /health` request
handler, by comparing the status it just computed with the one it computed last time. If nothing calls `/health`, no alert is
ever sent — even though the sync worker may be dead and the queue growing.

So **an external check must call `/health` regularly** (every 1–5 minutes). Options on a Windows shop PC:

```powershell
# Task Scheduler: hit /health every 5 minutes from the Hub PC (or any PC on the LAN)
schtasks /create /tn "AccessHubHealth" /sc minute /mo 5 /tr "powershell -NoProfile -Command \"Invoke-RestMethod http://localhost:8000/health | Out-Null\""
```

or any uptime tool pointed at `http://<hub-ip>:8000/health`. The same call also keeps the transition detector current. The
`deploy\network-check.ps1` script performs a one-off check (reachability, `/health`, folder rights, service account, sleep
setting) and changes nothing. Tracked as Roadmap item **R-6**.

## 2. `GET /health`

Unauthenticated, no personal data, safe to expose to monitoring.

```json
{
  "status": "ok",
  "uptime_seconds": 86400,
  "queue":  { "pending": 0, "needs_review": 0, "synced": 2894, "discarded": 3 },
  "access": { "reachable": true, "locked": false, "path_kind": "unc",
              "can_open": true, "folder_writable": true, "error": null },
  "mirror": { "parts_count": 1532, "parts_age_seconds": 41, "stale": false },
  "auto_sync": { "enabled": true, "interval_seconds": 15, "worker_alive": true },
  "workers": { "auto_sync": true, "mirror_refresh": true },
  "last_sync": { "ran_at": "…", "trigger": "auto", "processed": 3, "succeeded": 3, "failed": 0 }
}
```

### Status values

| `status` | Meaning | Typical cause | First action |
|---|---|---|---|
| `ok` | Everything checked is fine | — | — |
| `attention` | Rows are in `needs_review` | A part/project/employee did not resolve | Console → Queue → fix or discard |
| `degraded` | Access file missing, **or** the service account cannot open it, **or** auto-sync is enabled but its thread is dead | Share down, wrong service account, folder lacks Modify rights, a crashed worker | See the [Runbook](../RUNBOOK.md) and the table in [Network setup](../NETWORK_SETUP.md#troubleshooting) |

`access.path_kind` is `local`, `unc` or `mapped_drive` (the last is a misconfiguration for a service). `can_open: false` with
`reachable: true` means the file exists but this service identity cannot open it or create its `.laccdb` lock file.

### What `/health` does not cover

- The **email sender**, **reminder scheduler** and **follow-up pull** threads are not reported in `workers` (only `auto_sync` and `mirror_refresh` are). A dead email thread is invisible here; check the
  Email page's outbox for rows stuck in `pending`/`failed`. A dead follow-up pull looks like "customers answered but nothing changed": check the *Customer follow-up page* status line on the Users tab and `followup_pull_last`.
- **Access-backed cache freshness.** The mirror's age is reported, but the ~1-minute re-read of the Access-backed domains (settings, email, sign-off, time off, access levels…) has no age or success signal. If Access is read-only or a table is missing, one feature degrades quietly and the cause is in `hub.log`.
- **Queue age** is not reported — only counts. A single `pending` row that has been stuck for a day looks the same as a fresh one.
- **Backup freshness** is not reported ([Backup and DR](BACKUP-AND-DISASTER-RECOVERY.md) §2).
- The **write-through** push for timesheets has no health signal; use Timesheets → Reconcile.

## 3. Signals, by where to find them

| Signal | Where | Healthy looks like |
|---|---|---|
| Overall health | `/health`; console header pills | `ok` |
| Queue depth and parked rows | Console → Overview; `/health.queue` | `pending` near 0 between sync ticks; `needs_review` 0 |
| Sync history | Console → Sync history (`/api/sync-history`) | recent runs, `failed` 0 |
| Last sync age | `/health.last_sync.ran_at` (only runs that processed rows are logged) | within minutes of the last activity |
| Mirror freshness | `/health.mirror`, `/api/mirror/health` | `stale: false`, `parts_age_seconds` < refresh interval |
| Timesheet agreement with Access | Console → Timesheets → Reconcile | all weeks/days `match`; differences labelled `queued` clear on their own |
| Email delivery | Console → Email → Outbox; `/api/email/status` | no `failed` rows; `status: ok` |
| Reminder activity | Console → Inquiries → Reminders summary | series advancing; none stuck |
| Customer answers arriving | Users tab *Customer follow-up page* status; the `customer_quote_response` alert; `T_Inquiry.Customer_Response_Date` | An answer is applied within ~`FOLLOWUP_PULL_SECONDS` of the customer clicking |
| Weekly sign-off | Timesheets → week status; `timesheet_missing_submission` alert | Everyone with hours has submitted by the end of the week |
| Pending time-off requests | Timesheets → PTO; `time_off_pending_reminder` | None older than a day |
| Application log | `…\ProgramData\…\logs\hub.log` (+ `.1`–`.10`) | no repeating `ERROR` |
| Service output | `logs\service-stdout.log`, `service-stderr.log` | no tracebacks at start-up |
| Unauthenticated writes | `hub.log`: `UNAUTHENTICATED worker request` | none once `REQUIRE_WORKER_AUTH` is on |
| Update history | `updates\history.log` | each attempt `applied` |
| Database upgrade history | `db-upgrade-reports\` | one report per run |

## 4. Proposed service-level indicators

These are proposals to agree with the owner, expressed so each can be measured from `/health` or the queue.

| SLI | Measure | Proposed target |
|---|---|---|
| Hub availability | `/health` answers 200, polled every minute | ≥ 99.5 % over a rolling month (≈ 3.6 h) |
| Capture durability | accepted `201`s later lost | 0 |
| Sync freshness | age of the oldest `pending` row while Access is reachable | < 2 minutes at the 95th percentile |
| Parked rows | `needs_review` older than one working day | 0 |
| Mirror freshness | `parts_age_seconds` | < 2 × refresh interval |
| Timesheet integrity | mismatches (not `queued`) found by Reconcile | 0 |
| Alert latency | outage start → admin email | < 10 minutes (needs the §1 poller) |
| Customer-answer latency | customer clicks → applied in the Hub | < 2 minutes (`FOLLOWUP_PULL_SECONDS` plus a pull cycle) |
| Access-change latency | edit in Access → visible in the Hub | < 2 minutes (`MIRROR_REFRESH_SECONDS`) |

## 5. Alerts

### Sent today (email, when email is enabled)

There are **14 alert events**, seeded into Access `T_Email_AlertRules` (the rules are recorded in Access and re-read about once a minute — [ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)). All are enabled by default with **no recipients configured**, so nothing is delivered until an administrator adds recipients on the Email page.

| Event | When | De-duplication / cadence |
|---|---|---|
| `queue_needs_review` | a queued transaction cannot sync and is parked | per row |
| `hub_degraded` | `/health` transitions into `degraded` (**needs the §1 poller**) | one per 30 minutes |
| `hub_recovered` | `/health` returns to `ok` from `degraded` | one per 30 minutes |
| `pin_reset_requested` | a worker taps "Forgot PIN" | per request |
| `change_request_submitted` / `change_request_decided` | a timesheet change is requested / approved / declined | per request |
| `customer_quote_response` | a customer answered a quote follow-up email | per answer; set the recipient on the Email page |
| `time_off_pending_reminder` | time-off requests still waiting for a decision after a day | one reminder a day until decided |
| `time_off_revoked` | a worker revoked approved time off (a notice; the hours return to their balance) | per revocation |
| `time_off_changed` | a manager edited or revoked a worker's request (the worker is also emailed at the address on their Access contact) | per change |
| `timesheet_week_submitted` | a worker submitted their week (a notice; submitting locks the week) | per submission |
| `timesheet_week_decided` | a week was reopened or locked again by a manager | per decision |
| `timesheet_missing_submission` | workers with hours who have not submitted | once a day until submitted |
| `test_message` | "Send test email" in the console | — |
| Follow-up reminders (to customers) | per series schedule, inside the business-hours window (default 08:00–17:00 Chicago, Monday–Friday) | once per due date |

Alerts with a "full copy and a view-only copy" recipient split are configured per rule. Per-event recipients and on/off are edited in Console → Email → Rules. With **Send everything to** (test mode) set, all of them go
only to that address.

### Recommended additions

| Alert | Condition |
|---|---|
| Stuck queue | any `pending` row older than 15 minutes while Access is reachable |
| Parked row left unattended | `needs_review` older than a working day (the instant `queue_needs_review` email fires once; nothing repeats it) |
| Backup missing | newest backup older than 36 hours |
| Disk space | free space on the ProgramData drive < 10 % |
| Certificate expiry | if TLS is added |

## 6. Capacity and performance reference

From the load tooling in the repo (`access-hub/tools/loadtest.py`, `test_load_concurrency.py`) and the readiness work:
the design target is dozens of devices, ~1,500 parts, and a queue measured in thousands of rows. The console re-counts the queue on a
~4-second poll, which is why retention matters ([Backup and DR](BACKUP-AND-DISASTER-RECOVERY.md) §4). Re-run the load check against a
**throwaway** Hub after any change to the sync path:

```
python access-hub\tools\loadtest.py --url http://<hub-ip>:8000 --devices 40
```

Watch p95 enqueue latency and the error count. Do not point it at the production Hub or the live Access file.

## 7. Log reading cheat-sheet

| You see | It means |
|---|---|
| `UNAUTHENTICATED worker request: POST /api/queue …` | A device sent no token while enforcement is off. Expected until the app sends its token. |
| `write-through: Access unreachable (…); N row(s) stay queued` | Timesheet pushes are waiting; auto-sync will retry. |
| `notify('…') caught error (…)` | An email notification failed softly; the action itself succeeded. Check the Email page. |
| `Reopening Access connection and retrying…` | A transient Access/ODBC error; one retry was made. |
| `Rejected login for disabled account …` | A disabled user entered the right PIN. |
| `Stopped series #N for …: Status changed to …` | A reminder series ended because the inquiry moved on. |
