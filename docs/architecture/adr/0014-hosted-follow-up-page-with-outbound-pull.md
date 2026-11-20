# ADR-0014: A hosted customer follow-up page, with the Hub pulling answers outbound

| | |
|---|---|
| **Status** | Accepted |
| **Date** | 2026-10-10 (`0e6e5fa`, hosted page and pull); the earlier local page (`followup/app.py`) is kept as a fallback |
| **Relates to** | [ADR-0009](0009-durable-email-outbox-and-fail-soft-notifications.md), [ADR-0013](0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md) |

## Context

Quote follow-up emails go to customers outside the shop. Each email offers answers ("remind me in a month", "bought elsewhere", "please do not follow up again").
The customer's answer has to reach the Hub and change what happens next: stop, pause, remind later, unsubscribe, alert the staff.

The Hub PC sits on the shop LAN, behind a router, with a service that has write access to the company database. Exposing it to the internet so customers can click a link
would put the Hub's whole API and the Access file one misconfiguration away from the public. The first attempt, `followup/app.py`, was a small local page that had to be reached
through a tunnel — workable, but it meant keeping a tunnel to the Hub PC alive.

## Decision

Split the public surface from the Hub. A **small hosted page** (`followup/site`, on Netlify) takes the customer's answer; the **Hub PC calls out** to collect it.

```mermaid
sequenceDiagram
    autonumber
    participant H as Hub PC (shop LAN)
    participant C as Customer
    participant N as Hosted page (Netlify)
    H->>C: Email with signed link /notifications/quote/<token>?o=3
    C->>N: Open link
    N->>N: Verify token signature and expiry
    C->>N: Confirm answer (POST)
    N->>N: Store answer (id, option, reasons, note, time)
    loop every FOLLOWUP_PULL_SECONDS (60)
        H->>N: GET pull (Bearer FOLLOWUP_PULL_KEY), outbound HTTPS
        N-->>H: Up to 100 stored answers
        H->>H: Apply once (stop / pause / remind later / unsubscribe) and alert staff
        H->>N: POST ack (delete what was stored)
    end
```

**Properties of the design**

- **The Hub never accepts inbound traffic from customers.** All connections are Hub → Netlify.
- **A dedicated signing key.** Links are `<inquiry id>.<expiry>.<mac>` where the MAC is the first 32 hex characters of HMAC-SHA256 over a purpose prefix (`quote-response`) plus the id and expiry. `FOLLOWUP_SECRET` is used for nothing else, so the host holds **nothing that can open the dashboard** (contrast the Hub's own `DASHBOARD_SECRET`). The format is shared between `mailer/action_token.py` (Python) and `followup/site/lib/shared.mjs` (Node). The Node side has unit tests against the documented format; **no automated test mints a token in Python and verifies it in Node**, so the two are kept in step by hand.
- **Purpose-bound tokens.** The purpose prefix stops a token minted for a quote answer from being replayed against another kind of link that uses the same numeric id.
- **GET never records.** Recording needs a POST on purpose, because mail scanners open every link in an email and a GET must never unsubscribe anyone.
- **Abuse limits on the page.** 8 000-byte body cap; a honeypot field that silently "succeeds" for bots; only reasons the chosen answer actually offers are kept; free text only where the answer asks for it, capped at 1 000 characters; a 10-minute duplicate window so a double-click is one answer.
- **Hardened responses.** `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: no-referrer`, `noindex`, a strict Content-Security-Policy, and `no-store` on pages and functions.
- **Exactly-once on the Hub.** The Hub records each answer's id (`followup_pulled`) *before* acknowledging, so a lost acknowledgement cannot apply an answer twice.
- **Idle by default.** The puller does nothing until both a page address and `FOLLOWUP_PULL_KEY` are set; the console says "not set up".
- **Netlify holds data only transiently.** Stored answers are deleted when the Hub acknowledges them.

## Consequences

**Positive** — customers never reach the shop network; the Hub's attack surface is unchanged; the page can change look and wording without touching the Hub; an outage on either side is recoverable (answers wait on the host until pulled).

**Negative / accepted**
- **A new third party in the trust and data path** (Netlify, plus whoever owns its account and DNS). Customer answers, including free-text notes and an inquiry id, sit there until collected. See [Integrations](../INTEGRATIONS-AND-DEPENDENCIES.md) and [Data privacy](../../security/DATA-PRIVACY.md).
- **Two secrets must match on both sides** (`FOLLOWUP_SECRET`, `FOLLOWUP_PULL_KEY`) and live in the Hub's `hub.env` and in Netlify's environment. Anyone holding `FOLLOWUP_SECRET` can forge a valid answer link for any inquiry id; anyone holding `FOLLOWUP_PULL_KEY` can read and delete pending answers.
- **No per-address rate limit** on the answer function beyond the body cap, the honeypot and the duplicate window; the signature is the main control.
- **Answers are delayed** by up to `FOLLOWUP_PULL_SECONDS` plus the Hub's availability. If the Hub PC is down, answers accumulate and are applied when it returns.
- **Deployment is a separate procedure** (`netlify deploy --prod --build --skip-functions-cache`; the cache flag matters after changing environment variables) and a separate place to lose access to.
- **Links stay valid for 120 days** (`TOKEN_HOURS = 24 * 120`, "a customer may open an old email weeks later"). A forwarded email can therefore change the schedule of a quote for four months; the signature binds the link to one inquiry id, not to a recipient.

## Alternatives considered

| Option | Why not |
|---|---|
| Expose the Hub's own `/notifications/quote/...` route through a tunnel | Keeps a tunnel to the Hub PC alive and puts the whole API behind the same address. Retained only as a fallback (`followup/app.py`, port 8300 — never the Hub's own port). |
| Port-forward the Hub to the internet | Unacceptable exposure for a service with write access to the company database. |
| A hosted form that emails the answer to staff | Loses the automatic stop/pause/unsubscribe behaviour the follow-up depends on. |

## Evidence

`followup/site/` (`netlify.toml`, `netlify/functions/answer.mjs`, `pull.mjs`, `lib/shared.mjs`, `test/token.test.mjs`), `followup/README.md`,
`access-hub/mailer/followup_pull.py`, `mailer/quote_response.py`, `quote_response_routes.py`, `mailer/action_token.py` (`purpose`), `config.FOLLOWUP_*`;
`test_quote_response.py`; [GO-LIVE-CHECKLIST Part 4](../../GO-LIVE-CHECKLIST.md).
