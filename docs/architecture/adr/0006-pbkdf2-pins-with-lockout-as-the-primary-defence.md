# ADR-0006: PBKDF2 PIN hashing, with lockout as the primary defence

| | |
|---|---|
| **Status** | Accepted for the worker app (`T_AppUsers`). **Narrowed for timesheet staff by [ADR-0015](0015-owner-visible-timesheet-pins-shared-with-access.md)**: their 4-digit PIN is also kept in clear text and shared with Access. Lock-out limits are now editable on the dashboard (`T_Hub_Settings`), defaults unchanged. |
| **Date** | 2026-09-05 (`1f4e272`, `84638b4`) |

## Context

Workers sign in with a short numeric PIN. The previous backend hashed PINs with an **unsalted** HMAC-SHA256 over a
shared secret, with a plaintext fallback for rows never migrated. One leaked digest plus the secret broke every
account at once, and a 4-digit PIN has only 10,000 possibilities, so an unsalted hash is enumerated instantly.

## Decision

1. **Hash:** `pbkdf2_sha256$<iterations>$<salt_b64>$<digest_b64>` — 200 000 iterations, 16-byte random salt per user. The format is self-describing so the cost can be raised without a flag day (`needs_rehash`).
2. **Migrate silently.** `verify_pin` still accepts the two legacy shapes (a 64-hex HMAC is compared *only* as an HMAC, never falling through to the plaintext branch) and returns a modern hash for the caller to persist on that user's next successful login. Nobody is locked out on cutover day.
3. **Bound online guessing, because hashing cannot.** PBKDF2 raises the cost *per guess* but cannot make four digits strong. Lockout is the control that matters: `LOGIN_MAX_ATTEMPTS` (5) → `LOGIN_LOCKOUT_MINUTES` (15) for app users; 5 → 10 minutes for timesheet staff.
4. **Fail closed.** An empty PIN or an absent/empty stored value never matches, so an account with no PIN cannot be signed into.
5. **No enumeration.** Unknown name and wrong PIN return the same message; a disabled account is only revealed *after* a correct PIN; lockout state is returned only when it applies.
6. **Registration is not exposed.** Users are created by an administrator in the console, not self-service.

Timesheet staff use the same `hub_auth` code but a **separate lockout table**: the app-user directory is keyed on a bare
username, and a timesheet employee with the same name must not share a counter with an app user.

## Consequences

**Positive** — a leaked database no longer exposes PINs cheaply; no flag-day migration; consistent behaviour across two stores.

**Negative / accepted**
- A 4-digit PIN remains guessable by a patient attacker who can stay under the lockout (for example across many usernames). The lockout is per-name, not per-source-IP.
- Two PIN stores means a worker can have two PINs ([Roadmap](../../ROADMAP.md): unify identity).
- `LEGACY_PIN_SECRET` must match the retired server's secret until every account has migrated, and its default is a published string.
- Offline sign-in caches a salted verifier on the device for `OFFLINE_LOGIN_DAYS` (14); a lost device carries that verifier.

## Evidence

`hub_auth.py`, `login_throttle.py`, `auth_routes.py`, `Timesheet/auth.py`; `test_hub_auth.py`, `test_login_throttle.py`,
`test_auth_routes.py`, `test_unified_login.py`.
