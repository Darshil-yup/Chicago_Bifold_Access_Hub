# ADR-0005: Stateless, HMAC-signed tokens and cookies for sessions

| | |
|---|---|
| **Status** | Accepted — with a recorded follow-up to consolidate the four formats |
| **Date** | 2026-09 (dashboard cookie, timesheet token) → 2026-10 (worker token, action token) |

## Context

The Hub runs as one process on a shop PC that is also doing SMB I/O to Access. Workers share devices; a restart
during a shift must not sign everyone out; there is no cache server or user-session database to depend on, and the
client has no one to operate one.

## Decision

Sessions are **self-contained, signed, expiring values** verified with a server secret and `hmac.compare_digest`.
Nothing is stored server-side per session.

| Token | Shape | Carried as | Lifetime | Signing secret |
|---|---|---|---|---|
| Console session | `expiry.mac` | `cbf_hub_dash` cookie, `HttpOnly`, `SameSite=Lax`, path `/` | `DASHBOARD_SESSION_HOURS` (12) | `DASHBOARD_SECRET` (else derived from the password, else random per run) |
| Worker token | `name.role.expiry.mac` | `Authorization: Bearer` | 12 h (one shift) | `HUB_SECRET` / `SECRET_KEY` / `DASHBOARD_PASSWORD` / built-in fallback |
| Timesheet token | `base64(name\|role\|expiry).mac` | `Authorization: Bearer`, kept in `sessionStorage` | 12 h | per-install key minted into `timesheet.db` `settings` (insert-or-ignore, first writer wins) |
| Email action token | `req_id.expiry.mac` | link query string | 7 days, single purpose | `DASHBOARD_SECRET` fallback chain |

`/dashboard` is sent `no-store` so the browser's back/forward cache cannot redisplay the console after sign-out.
The timesheet token is deliberately kept in `sessionStorage`, not a cookie: on a shared shop PC it must not outlive the tab.

## Consequences

**Positive** — restarts and Hub moves do not sign anyone out; no session table to corrupt, migrate or back up; cheap verification; no third-party JWT dependency.

**Negative / accepted**
- **No server-side revocation.** A token is valid until it expires. The timesheet path re-reads `employees.active` and role on every request, so deactivating a timesheet user takes effect at once. The **worker token does not re-check `IsDisabled`**: disabling an app user blocks new sign-ins, but a token already issued works until it expires (≤ 12 h).
- Rotating a signing secret invalidates every token of that kind.
- Secret handling is uneven: the worker-token and action-token secrets fall back through several names to a **hard-coded default** when none is configured (see [Security](../../security/SECURITY.md#7-known-gaps-and-accepted-risks)). A deployment must set `DASHBOARD_PASSWORD`/`DASHBOARD_SECRET`.
- **Four near-identical formats** in four modules is duplication that invites drift. Consolidating onto one signing helper is logged in the [Roadmap](../../ROADMAP.md).
- The unified `/login` hands the timesheet token to the page once, in a redirect URL (`?login_token=`) that the page moves into `sessionStorage` and strips. It briefly appears in the address bar and server access logs.

## Alternatives considered

| Option | Why not |
|---|---|
| Server-side session table | State to persist, expire and back up; restarts would need to preserve it; no benefit at this scale. |
| JWT library | A new dependency and algorithm-confusion surface for what is a few lines of HMAC. |
| Cookie for every token | The timesheet app is used on shared PCs, where a cookie outlives the person. |

## Evidence

`dashboard_auth.py`, `worker_auth.py`, `Timesheet/auth.py`, `mailer/action_token.py`;
`test_dashboard_auth.py`, `test_worker_auth.py`, `test_unified_login.py`, `Timesheet/tests/`.
