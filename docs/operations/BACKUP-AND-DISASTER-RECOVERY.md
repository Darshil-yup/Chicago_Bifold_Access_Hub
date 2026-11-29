# Backup and disaster recovery

| | |
|---|---|
| **Status** | Current — revised 2026-11-20 for 1.6.x. Describes what exists, and says plainly where it falls short. **The picture changed in 1.6.22:** most of what a Hub-PC loss used to destroy now lives in Access ([ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)), which makes the **Access backup** the control that matters most. |
| **Audience** | Operators, the maintainer, the client's IT |
| **Companion docs** | [Runbook](../RUNBOOK.md) · [Data architecture](../architecture/DATA-ARCHITECTURE.md) · [Security](../security/SECURITY.md) |

> **Recovery objectives are proposals.** No RPO/RTO has been agreed with the client. The targets in §3 are what the design can
> realistically support; confirm them with the owner and record the agreed values here.

---

## 1. What has to survive, and what does not

| Item | Where | If lost | Backed up today? |
|---|---|---|---|
| **`DBMS_be.accdb`** | client file server / local disk | **The business record — and, since 1.6.22, the Hub's own records:** settings, email rules/templates/mailboxes/**outbox**, follow-up schedules, timesheet access levels, weekly sign-off, time off, workers' PINs, contacts. Catastrophic. | Not by the Hub — "the responsibility of whatever backs that server up" (`backup.ps1`). The database upgrade and merge tools save a dated copy beside the file before changing it (and never prune it). |
| **Contact documents** | The share, `...\Documnts\Contact\<ContactID>\` | The files (the rows are in Access) | With the share |
| **`pending_transactions.db`** | `C:\ProgramData\Chicago BiFold Access Hub\` | **Un-synced transactions** and login lock-out counters. Its email, reminder and settings tables are *copies* of Access records and rebuild | `backup.ps1` copies it (see §2 caveats) |
| **`timesheet.db`** | same | **Timesheet change requests** and the session-signing key (everyone signs in again). Everything else in it is a copy of Access and rebuilds — workers' PIN, active flag and name, hours, time off, sign-off, access levels | **No — `backup.ps1` omits it** |
| **`hub.env`** | same | Dashboard password, DB path, worker URL (re-creatable by re-running the wizard) **and `FOLLOWUP_SECRET` / `FOLLOWUP_PULL_KEY`** | **No** |
| **SMTP password** | Access `T_Email_Secrets`, DPAPI-encrypted | Unreadable on a different PC or Windows account — re-enter it | Cannot be restored by design |
| **Netlify account, site and DNS name** | outside the repository | The public follow-up page and its copy of the two keys. If the account is lost the page is lost | Nothing — record the owner and recovery route ([Security S-21](../security/SECURITY.md#7-known-gaps-and-accepted-risks)) |
| `mirror.db` | same | Nothing — rebuilt from Access | copied, but unnecessary |
| `image_cache/` | same | Nothing — cache | no |
| `logs\` | same | Diagnostics only | copied |
| Installed program | `C:\Program Files\Chicago BiFold Access Hub\` | Reinstall from the installer | n/a — keep the installer file |
| The installer + latest `.hubpkg` | developer / client | Cannot reinstall | keep copies of both off the Hub PC |
| Device outboxes | each phone | Only items not yet acknowledged | n/a — transient by design |

**Uninstalling preserves `ProgramData`**, so a reinstall on the same PC comes back with the queue and timesheet data intact.

## 2. The backup that exists, and its limits

`deploy/backup.ps1` takes a dated snapshot and prunes old ones:

```powershell
schtasks /create /tn "AccessHubBackup" /tr "powershell -File C:\path\deploy\backup.ps1" /sc daily /st 02:00
```

| Limit | Consequence | Fix |
|---|---|---|
| Copies `pending_transactions.db`, `mirror.db`, `logs` — **not `timesheet.db`, not `hub.env`** | A Hub-PC loss loses timesheet PINs and change requests | Add both to the list |
| Source folder is `<repo>\access-hub` | On an **installer** install the databases are in `ProgramData`, so the script finds nothing to copy and still prints "Backup written" | Point it at `%ProgramData%\Chicago BiFold Access Hub` (or accept a `-Source` parameter) |
| Plain file copy of live SQLite files | A copy taken mid-transaction can be torn (these two databases use SQLite's default rollback journal, so a consistent copy needs the SQLite online-backup API or a stopped service) | Use `sqlite3 <db> ".backup <dest>"` or Python `Connection.backup()` |
| Local destination (`D:\HubBackups`) by default | The backup dies with the PC | Copy to a second machine or the file server |
| 30-day retention, no verification | A silently corrupt backup is found at restore time | Periodically open a backup and `PRAGMA integrity_check` it |
| Does not touch Access or `hub.env` | The two places that now matter most are outside the script | Include `hub.env` in the copy; make the Access backup frequent and tested |
| No alert if it fails | Nobody notices | Monitor the folder's newest timestamp ([Monitoring](MONITORING-AND-ALERTING.md)) |

Because the Hub-only state is now small, the loss from these gaps is smaller than it was before 1.6.22 — but `hub.env`, the pending queue and change requests are still unprotected. These are tracked as Roadmap item **R-4**. Until fixed, the practical interim is: schedule the existing script, **and** separately
copy `timesheet.db` and `hub.env` (a quick `robocopy` of the whole ProgramData folder while the service is stopped, weekly, is enough).

## 3. Recovery objectives (proposed)

| Scenario | Proposed RPO (data lost) | Proposed RTO (time to recover) | Basis |
|---|---|---|---|
| Hub service crash or reboot | 0 | minutes | Auto-start; durable queue; device outboxes |
| Access unreachable for hours | 0 | until Access returns | Everything queues; nothing is lost |
| Hub PC lost, last backup < 24 h old | ≤ 24 h of un-synced queue rows and timesheet change requests; **nothing else** if Access is intact | 2–4 h with the installer on hand | Reinstall; settings, outbox, sign-off, time off and PINs come back from Access; re-enter the SMTP password and follow-up keys |
| Queue database corrupted | ≤ one backup interval of *un-synced* work (synced work is already in Access) | 30 min | Restore latest copy |
| Access database corrupted | Per the file-server backup — **including the Hub's settings, outbox, sign-off and time-off records** | Per the file-server backup + replay (§5.3) | Outside the Hub; more is at stake than before 1.6.22 |

## 4. Routine tasks

| Task | Frequency | How |
|---|---|---|
| Hub-state backup | daily | `backup.ps1` (after fixing §2) |
| Off-box copy of the backup | daily | file server / second PC |
| Access database backup | per client IT policy; **at least daily** | file server backup |
| Access compact & repair | monthly, with everyone out | Access → Database Tools |
| Queue retention purge | quarterly | `python access-hub\queue_maintenance.py --apply --vacuum` (dry run first) |
| Restore test | quarterly | Restore into a scratch folder, open with `sqlite3`, run `PRAGMA integrity_check`, start a throwaway Hub against it |
| Keep installer and latest `.hubpkg` safe | each release | store off the Hub PC |
| Record who owns the Netlify account and the DNS name | once, then on any staff change | in the client's password manager |
| Prune old `*.backup-<date>.accdb` and `*.merge-backup-<date>.accdb` files beside the database | after each upgrade or merge | by hand — the tools never delete them |

## 5. Recovery procedures

### 5.1 Hub service down or PC rebooted

Nothing to restore. `Get-Service ChicagoAccessHub`; if stopped, `nssm start ChicagoAccessHub`. Check `logs\service-stderr.log`.
Unsynced rows drain on their own once it is up; devices flush their outboxes on reconnect.

### 5.2 Hub PC lost or rebuilt

1. Install Windows, give the PC the **same fixed IP** (so phones and the QR still point at it).
2. Run `AccessHub-Setup-<ver>.exe` and answer the wizard (database path, dashboard password, share login if needed). The database upgrade is idempotent, so it is safe to decline or to re-run if the database was already upgraded.
3. Start the service and open `/health`: expect `ok`. Within about a minute the Hub re-reads Access: settings, alert rules, mailboxes, schedules, access levels, weekly sign-off, time off, and the workers' PIN, active flag and name all return.
   - The admin-unlock hash is kept in Access `T_Hub_Settings` and preferred over the seed's, so it **does not** revert to the shipped default as long as Access has one.
4. *Optional, if you have a backup:* stop the service, copy back `pending_transactions.db` (recovers un-synced transactions) and `timesheet.db` (recovers timesheet change requests), delete `mirror.db`, start again. Without them, only those two things are lost.
5. **Re-enter what cannot be restored:**
   - the **SMTP password** on the Email page — DPAPI ties it to the old machine, so it will not decrypt (the console says so);
   - the **follow-up keys** (*Access Hub Manager → Follow-up keys*, or `Set-FollowupKeys.bat`). If the old values are lost, set **new matching values on both the Hub and Netlify**; links already emailed stop verifying;
   - the test-mode redirect, if you were using one.
6. In the console, run **Timesheets → Reconcile** for the last few weeks: differences should be `queued`, not mismatches.
7. Re-apply any `.hubpkg` updates released after the installer version ([Deployment](../release/DEPLOYMENT-AND-RELEASE.md)).

### 5.3 Access database restored from backup

This is now the most delicate recovery, because Access holds the Hub's records as well as the business data. Restoring an older file **rolls back all of it**: yesterday's time-off approvals, weekly sign-offs, alert rules, follow-up schedules and queued emails, as well as transactions.
Two further effects follow from "Access wins" ([ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)) — **inferred from the design and not rehearsed**:

- On its next refresh the Hub treats the restored file as the record and may overwrite its own newer copy of those domains.
- Rows the Hub already marked `synced` since the backup are **not in the restored file**, and the Hub will not re-send them: it only drains `pending`. There is no built-in "replay since" tool (Roadmap **R-5**).

So, in this order:

1. **Stop the Hub service first.**
2. **Copy `pending_transactions.db` and `timesheet.db` aside** *before* starting the Hub again. They hold the Hub's newer view and are your only way to recover what the restored file lacks.
3. Restore Access; note the backup's timestamp.
4. Start the service. List queue rows with `synced_at` after that timestamp: `GET /api/queue?status=synced` (console session) or query the saved copy of `pending_transactions` directly.
5. Re-create them: for each, `INSERT` a copy with a **new** `client_txn_id` and `status='pending'` (the old id would be treated as already done), then let auto-sync write them. Before doing so, confirm the row is really absent from the restored file, or you will write it twice.
6. For timesheets, the quickest path is **re-saving the affected weeks**; then run Reconcile.
7. For the Hub-owned domains (time off, sign-off, alert rules, schedules), compare against the saved `timesheet.db` / queue copies and re-enter what was lost. The *Data merge* tool (`Merge-Databases.exe`) can copy rows another database has and this one lacks — time off, weeks, punches, quotes — without overwriting; preview first.

**This procedure has not been rehearsed against a real restore.** Do the first one on a copy. It is manual, error-prone work, and it is why the Access backup must be frequent and tested.

### 5.4 Queue database corrupted

Stop the service, move the bad file aside, restore the latest copy, start. Rows enqueued after the backup are gone from the Hub; a device
that received `201` has already dropped them from its outbox. Anything already `synced` is safe in Access. Check Access for the last
hour of expected activity and have workers re-enter anything missing.

### 5.5 Bad update

Automatic: the updater snapshots, applies, health-checks and rolls back by itself. If it reports a rollback, the Hub is on the previous
version and `updates\history.log` says why. For a failed *installer* run, run it again; it removes a stale service registration first.

## 6. Verification drill (do this once before go-live)

1. Take a backup with the intended procedure.
2. On another PC (or a scratch folder), restore it and open each database; run `PRAGMA integrity_check;` — expect `ok`.
3. Start a Hub against the copies with `ACCESS_DB_PATH` pointing at a **copy** of the Access file and `TS_WRITE_THROUGH=0`, and confirm `/health`.
4. Record the date, who ran it, and the result below.

| Date | By | Backup used | Result |
|---|---|---|---|
| — | — | — | not yet performed |
