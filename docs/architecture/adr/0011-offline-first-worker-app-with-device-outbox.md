# ADR-0011: The worker app is offline-first, with a durable on-device outbox

| | |
|---|---|
| **Status** | Accepted |
| **Date** | 2026-09 |
| **Relates to** | [ADR-0002](0002-durable-sqlite-queue-with-idempotent-sync.md), [ADR-0010](0010-staged-enforcement-of-worker-auth.md) |

## Context

Workers roam a warehouse; Wi-Fi drops. A screen that fails or spins when the Hub is unreachable teaches people to
write things on paper — the failure the system exists to prevent. Making the Hub durable is not enough if the entry
is lost between the worker's thumb and the Hub.

## Decision

- **Write locally first.** Every requisition, receiving, MTO and inventory submit is written to a durable outbox in device storage (`outbox_v1`, AsyncStorage) *before* any network call, then pushed to `POST /api/queue`.
- **Stable idempotency key.** Each outbox item gets one `client_txn_id` at creation and reuses it on every retry, so the Hub collapses duplicates.
- **Honest success.** The worker sees a success confirmation once the item is durably recorded on the device, even if the Hub is unreachable; a subscribable outbox exposes pending counts to the UI.
- **Retry on reconnect.** Items retry automatically; `attempts` and `last_error` are kept per item.
- **Offline sign-in.** A successful login returns an `offline` block — a salted PBKDF2 verifier cached on the device, bounded by `OFFLINE_LOGIN_DAYS` (14; `0` disables) — so a worker can still open the app through an outage. The device is expected to re-verify with the Hub whenever it can.
- **Same-origin by default.** The production bundle is built with `EXPO_NO_DOTENV=1` so a development `.env` cannot bake an absolute Hub URL into it; it falls back to a relative URL and is served by the Hub itself at `/`.
- **Requests time out** (AbortController) and are classified so "the Hub was never reached" is distinguishable from a server error.

## Consequences

**Positive** — workers keep working through an outage; no lost or doubled entries; one deployable artifact (the Hub serves the app).

**Negative / accepted**
- Device storage is an unencrypted-at-rest queue of pending business data; a lost phone carries unsent transactions and the offline verifier.
- The outbox type list (`requisition|receiving|mto|inventory`) is narrower than the Hub's queue types (`timesheet`/`clock` are written by the Hub, not the app).
- A replayed item meets whatever auth is in force at replay time — see [ADR-0010](0010-staged-enforcement-of-worker-auth.md), open question.
- Device-side behaviour is verified by hand and the Hub-side by `test_worker_resilience.py`; there is no automated end-to-end test of the app's outbox.

## Evidence

`inventory/frontend/lib/outbox.ts`, `lib/api.ts`, `contexts/OutboxContext.tsx`; `access-hub/auth_routes._offline_block`;
`deploy/build-web.ps1`; `test_worker_resilience.py`, `test_unified_login.py`.
