# Email Service Integration — Plan

Status: **proposed** · Branch target: `refactor/access-gateway` · Owner: Hub

The Hub already knows when something needs a human (a PIN reset, a timesheet
correction, a parked queue row, a degraded sync). Today the only way anyone finds
out is by opening the dashboard. This plan adds outbound email so the right
person is told, and adds an **Email** page to the Access Hub console to manage it.

---

## 1. Where we stand

### What exists today

| Capability | State | Where |
|---|---|---|
| Console with tabs: Overview, Queue, Timesheets, Clock, Inventory, Users, Notifications | Shipped (1.2.x) | `access-hub/templates/dashboard.html` |
| In-app "Notifications" tab: pending PIN resets and timesheet change requests, with a nav badge | Shipped | `console_routes.py` (`/change-requests`, `/change-requests/pending-count`) |
| Worker "forgot PIN" request that lands in that tab | Shipped | `auth_routes.py` (`POST /auth/pin-reset-request`) |
| Health signal: `ok` / `attention` / `degraded`, queue counts, Access reachable, last sync | Shipped | `GET /health`, Overview card |
| Background loops started in the app lifespan (mirror refresh, auto-sync) | Shipped | `main.py` (`_mirror_refresh_loop`, `_auto_sync_loop`) |
| Console auth (cookie + password, optional IP allow-list) and PBKDF2 hashing | Shipped | `dashboard_auth.py`, `hub_auth.py` |
| Settings stored in the Hub's own SQLite, changeable live with no restart | Shipped pattern | auto-sync toggle, worker app URL |
| Installer-managed config file | Shipped | `hub.env` under `C:\ProgramData\Chicago BiFold Hub` |

### What does not exist

- **No outbound email of any kind.** No SMTP or mail-API code, no settings, no templates, no dependency.
- No record of *who* should be told about *what*.
- No place in the console to configure or test any of it.
- Notifications are pull-only: nobody is told, they have to look.

### Constraints we must respect

- The Hub runs as a Windows service on one office PC, usually inside a LAN with limited outbound access. Email must **fail soft**: a mail outage can never block a sync, a login or a punch.
- Credentials must not be stored in plain text in the repo, logs, or API responses.
- Tests must never send real mail or touch the dev Access database.
- Same single-process rule as the rest of the Hub: one sender loop, no duplicate sends.

---

## 2. What we are aiming for

> When something needs attention, the right person gets a short, accurate email
> within about a minute, and an admin can see and control all of it from the Hub.

### Goals

1. **Event emails** to admins/supervisors:
   - PIN reset requested
   - Timesheet change request submitted (and the decision back to the requester)
   - Queue rows parked as "needs review"
   - Hub `degraded` (Access unreachable/locked, mirror stale) and recovery
   - Repeated sync failures
2. **Scheduled emails**:
   - Weekly timesheet reminder to employees with an empty or incomplete week
   - Weekly/daily digest to the owner (hours, queue health, open requests)
   - "Forgot to clock out" alert for open punches at end of day
3. **Admin page in the Hub** to configure the mail server, choose who gets what, preview templates, send a test, and review a delivery log.
4. **Safe by default**: off until configured, rate-limited, de-duplicated, retried, never blocking.

### Non-goals (for now)

- Inbound email parsing, replies, or two-way workflows.
- Marketing/bulk mail, attachments beyond a CSV export, rich HTML editors.
- SMS or push (the outbox design leaves room for them later).

---

## 3. Design

### 3.1 Flow

```mermaid
flowchart LR
    E1[PIN reset request] --> N
    E2[Change request] --> N
    E3[Queue parked / sync fails] --> N
    E4[Health degraded] --> N
    E5[Scheduler: weekly reminder, digest, open punch] --> N
    N["notify(event, payload)"] --> R{Rules: enabled?<br/>recipients?<br/>dedupe window?}
    R -- no --> X[drop, log]
    R -- yes --> O[(email_outbox<br/>SQLite)]
    O --> W[Sender loop<br/>one thread]
    W --> P{Provider}
    P --> S[SMTP]
    P --> G[Microsoft Graph]
    W -->|ok| D[sent]
    W -->|error| B[backoff retry, then failed]
    O --> UI[Console: Email page<br/>settings, rules, log, test]
```

The shape deliberately copies the transaction queue: **write the intent to a
durable table first, send from one worker, retry with backoff, park what cannot
be sent.** Callers only ever call `notify()`, which is an insert and cannot fail
the request that triggered it.

### 3.2 Provider choice

| Option | Pros | Cons | Verdict |
|---|---|---|---|
| **SMTP** (stdlib `smtplib`) | No dependency, works with Microsoft 365, Gmail, any relay | Basic auth is being retired on Microsoft 365; Gmail needs an app password | **Build first** |
| **Microsoft Graph** `sendMail` | Modern auth, fits a Microsoft 365 tenant | App registration, tenant admin consent, new dependency | Second provider behind the same interface |
| Transactional API (SendGrid, SES) | Deliverability | Third-party account and cost for a small shop | Not now |

Both providers implement one small interface (`send(message) -> result`), so
adding Graph later does not touch the rest of the system. **Open question 1**
decides which goes first.

### 3.3 Data model (Hub SQLite, alongside `pending_transactions.db`)

```text
email_settings    key, value                          # provider, host, port, tls, from, reply-to, enabled
email_secrets     key, value_encrypted                # password / client secret, write-only from the UI
email_rules       event, enabled, recipients, mode    # mode: instant | digest
email_outbox      id, event, to, subject, body_text, body_html,
                  dedupe_key, status, attempts, next_attempt_at,
                  last_error, created_at, sent_at     # status: queued | sending | sent | failed | suppressed
```

- `dedupe_key` (for example `queue_parked:<row id>`) plus a time window stops one
  fault from sending fifty emails.
- Secrets are encrypted with Windows DPAPI (machine scope) so the service can
  read them but a copied database cannot. Fallback for dev: an env var.
- The password is **write-only**: the API never returns it, the page shows
  "set" / "not set".

### 3.4 Sending rules

- One sender thread, started in the app lifespan next to the existing loops.
- Retry with exponential backoff (1m, 5m, 30m, 2h), then `failed` with the error kept.
- Global rate limit and per-event cooldown; digest mode batches many events into one mail.
- Mail failure is logged and shown on the page; it never raises into a request.
- Dev/test: a `console` provider that writes to the log, and tests use a fake provider.

### 3.5 Security

- Admin-only: every email route sits behind `require_dashboard`, like the rest of the console.
- No credentials in logs, responses, `/health`, or git. `hub.env` holds only non-secret defaults.
- Recipient list is restricted to addresses an admin has entered; no event payload can inject a recipient or header (subject/body are sanitised, newlines stripped from headers).
- Worker-facing messages (reminders) never include other people's data.

---

## 4. Implementation steps

Each phase is shippable on its own and ends with passing tests.

### Phase 0 — Decisions (before code)
1. Answer the open questions in section 7 (provider, sender address, where employee emails live).
2. Confirm outbound access from the Hub PC to the mail host (port 587 or 443) with `Test-NetConnection`.

### Phase 1 — Mail core, no UI
1. New module `access-hub/mailer/` with `provider.py` (interface), `smtp_provider.py`, `console_provider.py`.
2. New `email_store.py`: create the four tables on startup (`CREATE TABLE IF NOT EXISTS`, same style as `Timesheet/db.py`), plus helpers to enqueue, claim, mark sent/failed.
3. `notify(event, payload, *, dedupe_key=None)` in `mailer/notify.py`: look up the rule, resolve recipients, render, insert into the outbox.
4. Templates in `access-hub/mailer/templates/` (plain text first, small HTML wrapper with the Chicago BiFold header); one file per event.
5. Sender loop `_email_sender_loop` in `main.py`, started in `lifespan`, honouring a stop event like the other loops.
6. Config in `config.py`: `EMAIL_ENABLED` (default off), `EMAIL_PROVIDER`, `EMAIL_DEV_REDIRECT` (send everything to one address while testing).
7. Tests: store claim/retry/backoff, dedupe, rate limit, SMTP provider against a local fake server, failure never raises into the caller.

### Phase 2 — Wire the events
1. PIN reset: call `notify("pin_reset_requested", ...)` in `auth_routes.request_pin_reset` after the row is saved.
2. Change request: notify on submit, and notify the requester on approve/decline in `console_routes`.
3. Queue: notify when rows become `needs_review` and when sync runs fail repeatedly (`sync_runner.py`), keyed so one bad row mails once.
4. Health: notify on transition into and out of `degraded` (compare to the previous state, do not mail on every poll).
5. Tests: each trigger enqueues exactly one outbox row; repeats are suppressed.

### Phase 3 — Scheduled mail
1. Small scheduler loop (or reuse the sender tick) with a persisted "last run" per job so a restart does not resend.
2. Jobs: weekly timesheet reminder, owner digest, end-of-day open-punch alert.
3. Per-employee opt-out and a quiet-hours window.
4. Tests with an injected clock.

### Phase 4 — Email page in the Access Hub (next section)

### Phase 5 — Hardening and delivery
1. Add `EMAIL_*` defaults to the installer's `hub.env` and `.env.example`; document in the Runbook (playbook: "Emails are not arriving").
2. Add an email check to the post-install health verification (skipped when disabled).
3. Update `CLIENT-INSTALL.md` and `docs/NETWORK_SETUP.md` (outbound port, SPF/DKIM note for the client's domain).
4. Build as the next minor installer version.

---

## 5. Building the Email page in the Hub

The console is one page (`templates/dashboard.html`) of `hub-detail` sections
switched by `data-anchor`, with nav entries in `_hubnav.html`. The Email page
follows that pattern exactly, so it needs no new framework.

### 5.1 Page layout

```mermaid
flowchart TB
    subgraph EMAIL[Email]
      direction TB
      A[Status strip: enabled, provider, last send, queued, failed]
      B["Connection: provider, host, port, security, username, password (write-only), from, reply-to, Send test"]
      C[Rules: one row per event with on/off, recipients, instant or digest]
      D[Templates: pick event, edit subject and text, live preview]
      E[Delivery log: filter by status/event, retry, view error]
    end
    A --> B --> C --> D --> E
```

### 5.2 API (new `email_routes.py`, router included in `main.py`, all behind `require_dashboard`)

| Method and path | Purpose |
|---|---|
| `GET /api/email/status` | enabled flag, provider, queued/failed counts, last success and last error |
| `GET /api/email/settings` | non-secret settings; secrets reported only as `set` / `not set` |
| `PUT /api/email/settings` | save settings; a blank password field means "keep the current one" |
| `POST /api/email/test` | send a test message to a given address and return the provider result |
| `GET /api/email/rules`, `PUT /api/email/rules/{event}` | recipients, enabled, instant vs digest |
| `GET /api/email/templates/{event}`, `PUT ...`, `POST .../preview` | edit and render with sample data |
| `GET /api/email/outbox?status=&event=&limit=` | delivery log |
| `POST /api/email/outbox/{id}/retry`, `DELETE .../{id}` | requeue or discard a failed message |

Use `extra="forbid"` Pydantic models (as the existing console routes do) and
validate addresses with `email-validator`.

### 5.3 Steps

1. **Nav and shell.** Add an "Email" item to `_hubnav.html` and an empty `<section class="hub-detail" data-anchor="email" id="detail-email" hidden>` to `dashboard.html`, copying the Notifications section's header and chip markup.
2. **Backend first.** Implement `email_routes.py` with the endpoints above against the Phase 1 store; add `test_email_routes.py` (auth required, secret never returned, blank password keeps the old one, invalid address rejected).
3. **Status strip.** Fetch `/api/email/status` on tab open and on the existing poll interval; show a red "failed" count that links to the log filtered to failed.
4. **Connection card.** Form bound to settings, "Save" and "Send test email". Show the provider result inline (success, or the exact SMTP error such as authentication or TLS).
5. **Rules table.** One row per event with a toggle, a recipients field (comma separated, validated), and an instant/digest select. Saving a row calls `PUT /rules/{event}`.
6. **Templates.** Dropdown of events, subject and body fields, **Preview** rendered server-side with sample data so what is shown is what is sent.
7. **Delivery log.** Table with status chips (reuse the Queue tab's styles), error text on hover, and Retry/Discard actions.
8. **Notifications badge link.** Where the Notifications tab lists a PIN reset or change request, show a small "emailed to X" note once Phase 2 is live.
9. **Polish.** Empty state ("Email is off. Connect a mail server to start."), disabled controls while saving, dark-mode check, mobile width check, `test_dashboard_template.py` updated for the new anchor.
10. **Docs and screenshots.** Add the page to the Runbook and root README with a screenshot.

---

## 6. Testing and rollout

| Layer | Approach |
|---|---|
| Unit | store, dedupe, backoff, template rendering, header sanitising |
| Provider | local fake SMTP server (`aiosmtpd`); never a real host |
| API | auth required, secrets write-only, validation errors |
| Integration | trigger a PIN reset and a parked row; assert one outbox row each and one send |
| Isolation | tests force `EMAIL_PROVIDER=fake` and use temp databases, never the dev Access file |
| Rollout | ship disabled; enable with `EMAIL_DEV_REDIRECT` pointing at the developer; verify; then set real recipients |

Rollback is a single switch: `EMAIL_ENABLED=0` (or the toggle on the page) stops
sending immediately and leaves the outbox intact.

---

## 7. Open questions

1. **Which mail system does the client use?** Microsoft 365, Google Workspace, or an on-site server decides SMTP vs Graph first.
2. **Sender address.** A dedicated mailbox such as `hub@<client domain>` is much better than a person's account.
3. **Where do employee email addresses live?** If `T_Contacts` (or another Access table) already holds them, the Hub can read them through the mirror; otherwise add a field to the Users page. This must be checked against the schema before Phase 3.
4. **Who receives each event?** Needs a short list from the owner (admins, supervisors, owner digest).
5. **Reminder policy.** Which day and time for the weekly timesheet reminder, and which roles are exempt?
6. **Network.** Is outbound port 587 (or 443 for Graph) allowed from the Hub PC?

---

## 8. Summary

| | Now | After this plan |
|---|---|---|
| Alerts | Pull only (open the dashboard) | Pushed by email within about a minute |
| Config | Env file | Email page in the Hub, no restart |
| Reliability | n/a | Durable outbox, retries, dedupe, never blocks the Hub |
| Visibility | Notifications tab | Notifications tab plus delivery log and status |
