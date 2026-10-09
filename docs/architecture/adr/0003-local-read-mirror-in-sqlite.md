# ADR-0003: Serve reads from a local SQLite mirror that is rebuilt from Access

| | |
|---|---|
| **Status** | Accepted (one documented option is unimplemented — see Consequences) |
| **Date** | 2026-09-03 (`0326105`) |

## Context

The parts catalogue (~1,500 rows), project list and inquiry pipeline are read constantly by every device. Reading
them from an Access file on a file server makes every screen depend on share latency and lock state.

## Decision

The Hub keeps a **read-only copy** in `mirror.db` (SQLite, WAL mode: many concurrent readers, one writer — the
refresh job). It refreshes on a timer (`MIRROR_REFRESH_SECONDS`, default 600) and on demand
(`POST /api/mirror/refresh`, console-authenticated).

- **Whole-table transactional swap**, not row diffing: the dataset is small, and readers see all-old or all-new, never a mixture.
- **Disposable.** Nothing in it is authoritative; deleting the file loses nothing.
- **Stale-but-served.** If a refresh fails, the old data keeps being served; `/health` and `/api/mirror/health` report age and a `stale` flag past `MIRROR_STALE_SECONDS` (3600).
- Row shape matches what the app already expected, so the frontend change was a base-URL swap.

## Consequences

**Positive** — fast and always-up reads; the app works through a share outage; no Access round-trip per keystroke in the part picker.

**Negative / accepted**
- Reads can be up to one refresh interval behind Access.
- **The Postgres option is documented but not implemented.** `config.py` says `MIRROR_DB_URL` may be a `postgresql://` URL, and the original plan preferred Postgres, but `mirror/store.py` accepts `sqlite:` URLs only (its error text: "Postgres backend is a later add"). SQLite was judged sufficient for ~1.5k parts and dozens of devices. Treat the config comment as wrong until a backend exists (logged in the [Roadmap](../../ROADMAP.md)).
- A refresh that fails silently for hours is visible only through the stale flag.

## Alternatives considered

Read Access directly (latency, locking) · PostgreSQL mirror (an extra service to install and run, with no demonstrated need at this scale).

## Evidence

`mirror/store.py`, `mirror/refresh.py`, `mirror/routes.py`; `test_mirror_store.py`, `test_mirror_refresh.py`, `test_mirror_routes.py`.
