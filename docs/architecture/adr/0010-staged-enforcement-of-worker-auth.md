# ADR-0010: Issue worker tokens now, enforce them later (`REQUIRE_WORKER_AUTH`)

| | |
|---|---|
| **Status** | Accepted — **transitional**; the shipped default leaves the worker API open |
| **Date** | 2026-10 |
| **Owner of the follow-up** | See [Roadmap](../../ROADMAP.md), item R-1 |

## Context

`POST /api/auth/login` used to verify a PIN and return `{"success": true, "name", "role"}` — no token, no cookie. The
app remembered the answer locally, so every later call arrived with no credential. The consequence was demonstrated:
an anonymous `POST /api/inventory/update_row` rewrote a real inventory count in Access (quantity 3 → 4242), and an anonymous
`POST /api/queue` enqueued a requisition that auto-sync then wrote for real.

The shop floor runs a **built** Expo bundle (`deploy/webroot`). Turning enforcement on before that bundle sends tokens
would lock every worker out of requisition, receiving, MTO and inventory mid-shift.

## Decision

Close the hole in two steps so no one is locked out:

1. **Now:** login returns a signed `token`; `current_worker` accepts it (header, or `?token=` as a fallback for awkward offline-replay paths) and, when it is missing or invalid and enforcement is off, **allows the call but logs a warning** naming the method, path and client address.
2. **Later:** set `REQUIRE_WORKER_AUTH=1` and the missing/invalid-token case returns `401`.

The dependency is already attached to `POST /api/queue`, every `/api/inventory/*` route, `/api/projects/{n}/parts` and the today-count routes, so enforcement is a configuration change, not a code change.

## Consequences

**Positive** — no outage during rollout; the warning log shows exactly which callers still send no token; the same dependency covers every worker route.

**Negative / accepted — read this before relying on the LAN boundary**
- **While the flag is off, anyone who can reach port 8000 can write to the queue and edit inventory rows.** The Hub must stay on a trusted shop LAN. The installer's firewall rule is `profile=any`, which does not restrict the network profile.
- Read endpoints (`/api/parts`, `/api/projects`, `/api/mirror/health`) are intentionally open; `PATCH /api/queue/{id}/mark-synced` and `POST /api/heartbeat` have no auth dependency at all ([Security](../../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- Tests pin the flag **off** in `conftest.py`; `test_worker_auth.py` switches it on per test, so enforcement itself is tested.

## Open design question (maintainer's analysis, not stated in the code)

The app's current `lib/api.ts` already attaches `Authorization: Bearer <token>` when it holds one. Before flipping the flag, check
that the *deployed* bundle does the same, and decide what an **offline-queued submission** should do when it is replayed
after its 12-hour token has expired: it would be rejected at `POST /api/queue`. Options: refresh the token on reconnect
before replaying, accept an expired-but-validly-signed token for `POST /api/queue` within a grace window, or lengthen the
lifetime. This is the likely reason enforcement has not been switched on, and it deserves an explicit decision.

## Evidence

`worker_auth.py` (module docstring), `config.REQUIRE_WORKER_AUTH`, `inventory_routes.py`, `main.enqueue_transaction`,
`inventory/frontend/lib/api.ts`; `test_worker_auth.py`.
