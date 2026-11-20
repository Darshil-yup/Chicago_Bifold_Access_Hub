# ADR-0009: A durable email outbox, fail-soft notifications, and signed one-click decisions

| | |
|---|---|
| **Status** | Accepted — the **delivery design** (fail-soft notify, outbox, backoff, DPAPI, signed links) stands. Its **storage statements are superseded by [ADR-0013](0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)**: rules, templates, mailboxes, settings, the outbox and reminder schedules are now recorded in Access, with the Hub keeping a refreshed copy. The "zero modifications to the MS Access database" statement no longer holds. |
| **Date** | 2026-10-05 (plan, `ab8730f`) → 2026-10-08 (implementation, `c7df744`) — see [EMAIL-INTEGRATION-PLAN](../../EMAIL-INTEGRATION-PLAN.md) |

## Context

The Hub needs to tell an administrator things they would otherwise miss: Access became unreachable, a worker asked for
a timesheet change or a PIN reset, a quote needs a follow-up. Email must never get in the way of the work it reports on,
SMTP is unreliable from a shop PC, and the credentials involved are sensitive.

## Decision

- **Fail-soft entry point.** `mailer.notify(event, context, dedupe_key=…)` **never raises and never blocks** the caller. A broken mail configuration cannot turn a good timesheet save into an error.
- **Durable outbox.** Messages are rows in `email_outbox` (in the queue database). A background sender drains it through a provider (`smtp`, `console` for development, `fake` for tests) with exponential backoff `1 m, 5 m, 30 m, 2 h` and **4 attempts**, then marks the row failed for a human (`/api/email/outbox/{id}/retry`).
- **De-duplication.** A `dedupe_key` with a window stops alert storms (for example `hub_degraded` is limited to one per 30 minutes; recovery is announced once).
- **Runtime-switchable.** `enabled`, rules (per event: recipients and mode) and the test-mode redirect are settings in the database and **win over** environment defaults, so an administrator changes them live from the console.
- **Test mode.** A `dev_redirect` address captures *all* outbound mail while set, with a banner in the console.
- **Secrets.** SMTP passwords are stored encrypted with **Windows DPAPI** (portable fallback only for dev/tests), are write-only through the API, and are never logged. If the Windows account running the service changes, the password becomes undecryptable and the console says to re-enter it.
- **Injection hardening.** CR/LF are stripped from header fields; recipients are parsed, validated, de-duplicated and lower-cased.
- **One-click decisions.** Emails about worker requests carry **Accept/Decline** links containing an HMAC-signed, single-purpose, 7-day token. The link opens a review card on the Hub; the decision is recorded there. The same request can be decided from the console.
- **Reminders reuse the outbox.** The follow-up scheduler only *enqueues*; sending happens through the same path. It sends in a configurable `America/Chicago` window (default 08:00–17:00, Monday–Friday), once per due date, per-sender daily caps, and stops a series when the inquiry's status changes. It makes **no changes to Access**.

## Consequences

**Positive** — email problems are visible and recoverable in the console; no lost alerts across restarts; credentials are not in plain text on disk.

**Negative / accepted**
- The outbox shares `pending_transactions.db`; email volume competes (lightly) with the queue for the same file.
- DPAPI ties a stored password to the Windows account running the service — a service-account change requires re-entering it.
- An Accept/Decline link is a bearer credential for 7 days: anyone holding the email can decide that request (see [Security](../../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- Requires outbound TCP 587/465 and a correctly aligned SPF/DKIM sender, which is the client's IT responsibility ([Network setup](../../NETWORK_SETUP.md) §6).

## Alternatives considered

Send inline from the request (a mail outage blocks work) · a hosted transactional-mail API (a new external dependency and credential for a LAN-only system) · store the SMTP password in `hub.env` (plain text).

## Evidence

`mailer/notify.py`, `email_store.py`, `sender.py`, `security.py`, `action_token.py`, `reminder_scheduler.py`, `reminder_store.py`,
`notification_decision_routes.py`; `test_mailer.py`, `test_mailer_events.py`, `test_email_routes.py`, `test_notification_decision.py`,
`test_reminder_*.py`.
