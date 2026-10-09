# Backup and disaster recovery

| | |
|---|---|
| **Status** | Current — describes what exists on 2026-10-08, and says plainly where it falls short |
| **Audience** | Operators, the maintainer, the client's IT |
| **Companion docs** | [Runbook](../RUNBOOK.md) · [Data architecture](../architecture/DATA-ARCHITECTURE.md) · [Security](../security/SECURITY.md) |

> **Recovery objectives are proposals.** No RPO/RTO has been agreed with the client. The targets in §3 are what the design can
> realistically support; confirm them with the owner and record the agreed values here.

---

## 1. What has to survive, and what does not

| Item | Where | If lost | Backed up today? |
|---|---|---|---|
| **`DBMS_be.accdb`** | client file server / local disk | **The business record.** Catastrophic. | Not by the Hub — "the responsibility of whatever backs that server up" (`backup.ps1`). The DB upgrade tool also saves a dated copy beside the file before changing it. |
| **`pending_transactions.db`** | `C:\ProgramData\Chicago BiFold Access Hub\` | Un-synced transactions, auto-sync settings, the **email outbox, rules, encrypted SMTP secret, sender profiles and reminder series** | `backup.ps1` copies it (see §2 caveats) |
| **`timesheet.db`** | same | Timesheet **PIN hashes, change requests**, the roster's contact links, and any hours/punches not yet written to Access | **No — `backup.ps1` omits it** |
| **`hub.env`** | same | Dashboard password, DB path, worker URL (re-creatable by re-running the wizard) | **No** |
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
| No alert if it fails | Nobody notices | Monitor the folder's newest timestamp ([Monitoring](MONITORING-AND-ALERTING.md)) |

These are tracked as Roadmap item **R-4**. Until fixed, the practical interim is: schedule the existing script, **and** separately
copy `timesheet.db` and `hub.env` (a quick `robocopy` of the whole ProgramData folder while the service is stopped, weekly, is enough).

## 3. Recovery objectives (proposed)

| Scenario | Proposed RPO (data lost) | Proposed RTO (time to recover) | Basis |
|---|---|---|---|
| Hub service crash or reboot | 0 | minutes | Auto-start; durable queue; device outboxes |
| Access unreachable for hours | 0 | until Access returns | Everything queues; nothing is lost |
| Hub PC lost, last backup < 24 h old | ≤ 24 h of queue changes and timesheet PIN/request changes | 2–4 h with the installer on hand | Reinstall + restore two databases |
| Queue database corrupted | ≤ one backup interval of *un-synced* work (synced work is already in Access) | 30 min | Restore latest copy |
| Access database corrupted | Per the file-server backup | Per the file-server backup + replay (§5.3) | Outside the Hub |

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

## 5. Recovery procedures

### 5.1 Hub service down or PC rebooted

Nothing to restore. `Get-Service ChicagoAccessHub`; if stopped, `nssm start ChicagoAccessHub`. Check `logs\service-stderr.log`.
Unsynced rows drain on their own once it is up; devices flush their outboxes on reconnect.

### 5.2 Hub PC lost or rebuilt

1. Install Windows, give the PC the **same fixed IP** (so phones and the QR still point at it).
2. Run `AccessHub-Setup-<ver>.exe` and answer the wizard (database path, dashboard password, share login if needed). The database upgrade is idempotent, so it is safe to decline or to re-run if the database was already upgraded.
3. Stop the service: `nssm stop ChicagoAccessHub`.
4. Copy the backed-up `pending_transactions.db` and `timesheet.db` over the new ones in `C:\ProgramData\Chicago BiFold Access Hub\`. Delete `mirror.db` (it rebuilds).
   - If you have **no** `timesheet.db` backup, the installer seeded a roster from the bundled copy: workers regain accounts but **lose any PINs they changed and any pending change requests**, and the admin password reverts to the seed's ([Security S-0](../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
5. Start the service. Open `/health`: expect `ok`.
   - **Re-enter the SMTP password** on the Email page. It is stored encrypted with Windows DPAPI, which ties it to the machine/account that saved it, so it will not decrypt on a new PC (the console shows a clear message). Re-check the test-mode redirect while you are there.
6. In the console, run **Timesheets → Reconcile** for the last few weeks: differences should be `queued`, not mismatches.
7. Re-apply any `.hubpkg` updates released after the installer version ([Deployment](../release/DEPLOYMENT-AND-RELEASE.md)).

### 5.3 Access database restored from backup

Rows the Hub already marked `synced` since that backup are **not in the restored file**, and the Hub will not re-send them: it only
drains `pending`. There is no built-in "replay since" tool (Roadmap **R-5**). Until one exists:

1. Stop the service before restoring Access.
2. Restore Access; note the backup's timestamp.
3. Start the service. List queue rows with `synced_at` after that timestamp: `GET /api/queue?status=synced` (console session) or query `pending_transactions` directly.
4. Re-create them: for each, `INSERT` a copy with a **new** `client_txn_id` and `status='pending'` (the old id would be treated as already done), then let auto-sync write them.
5. For timesheets, the quickest path is **re-saving the affected weeks**, or running the migration 008 pattern (it backfills clock rows from `timesheet.db`); then run Reconcile.

**This procedure has not been rehearsed against a real restore.** Do the first one on a copy. Before re-creating a row, confirm it is really absent from the restored Access file, or you will write it twice. It is manual, error-prone work, and it is why the Access backup must be frequent.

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
