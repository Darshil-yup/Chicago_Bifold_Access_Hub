# Company Assistant (version 1) - design

Date: 2026-11-02. Status: draft for review. Nothing is built.

## 1. Purpose

A chat box on the Hub's web pages where workers and office staff ask plain questions about live company data and get an exact answer, for example:

- "What is the status of quote 1570?" / "what's happening with Acme?" / "quote for john@acme.com"
- "What were Chris's clock hours last Friday?"
- "Report for this week."

The assistant never invents data. A language model may help *understand* a question; it never writes a number into an answer.

## 2. Decisions taken (with the reason)

| # | Decision | Reason |
|---|---|---|
| 1 | Chat box lives on the Hub web pages only (admin dashboard and timesheet page). Phone app and e-mail are out. | Both example questions come from people at those pages; the phone app is a separate build. |
| 2 | Quote questions: only people who can already open the quotes pages in the dashboard, plus the Admin and Sales roles. | Matches how the Hub works today; no change to the Access tables. A per-role "Quotes" permission row can follow later. |
| 3 | Version 1 answers from **live data only**. Company documents (policies, how-to) are version 2. | Data lookups are exact and testable; document answers need the client's real documents to tune. |
| 4 | **The model only translates; code writes the answer.** A pattern matcher runs first, a local model is the fallback parser, and templates build the reply from the real values. | A small model can misstate a number; it cannot misstate one it never writes. Also keeps most questions off the model, so speed does not depend on the client's GPU. |
| 5 | The model runs **locally** (no API key, no internet, no outside service). | Customer names, e-mails and worker hours stay on the Hub PC. |
| 6 | Read-only. No approving, editing, sending or changing anything. | Smallest safe first version. |
| 7 | No training or fine-tuning on the database. | A trained snapshot goes stale, cannot enforce who may see what, and states facts loosely. Live lookups are always current. |

## 3. Scope

**In version 1**

- Four lookups: `quote_status`, `clock_hours`, `my_hours`, `week_report` (section 5).
- English questions, one question at a time (no follow-up context).
- Chat panel on the dashboard and the timesheet page; example questions as hints.
- Answer text with a "Source ... as of HH:MM" line; a "wrong answer?" flag.
- Audit log (Admin-only view), settings switches to turn the assistant, or only the model, off.

**Out of version 1** (candidates for later): company-document answers, more modules' lookups, follow-up questions, other languages, phone app, any action (approve, edit, send), a per-role "Quotes" permission row.

## 4. Architecture

New package `access-hub/assistant/`; one router (`POST /api/assistant/ask`, `GET /api/assistant/log` for Admin) registered in `access-hub/main.py` beside the other routers. A unit has one job and a clear interface:

| Unit | Does | Depends on |
|---|---|---|
| `interpret` | question text -> `Request{lookup, person?, date?, date_to?, quote_ref?, text?}`. Pattern matcher first; local-model fallback only if the matcher finds nothing. Unknown -> `Unknown`. | `model_client` (optional) |
| `resolve` | names and dates to exact values. Dates from the server clock ("last Friday" -> `2026-10-30`). Names against the employee list: 0 matches -> not found; several -> a question back. | `Timesheet.db` employees |
| `lookups` | one read-only function per lookup; each declares the permission it needs and returns structured values plus the "as of" time. | existing Timesheet and mirror-store code |
| `guard` | decides, per lookup and asker, allow or refuse with a fixed message, **before** any data is read. | `Timesheet/access.py`, dashboard session |
| `answer` | templates turn lookup values into the reply text and the source line. No model involved. | none |
| `audit` | stores every question, lookup, asker and answer; purge after N days. | its own SQLite file `assistant.db` in the Hub data folder (never `timesheet.db` or the queue DB, so it cannot cause write locks there) |
| `model_client` | calls the local model runner, validates its one-line structured reply, enforces a timeout. | local runner (HTTP, 127.0.0.1) |

**Flow:** `ask` -> identify asker -> `interpret` -> `resolve` -> `guard` -> `lookups` -> `answer` -> `audit` -> reply.

The model is used only inside `interpret`. If it is off, missing, slow (over about 20 seconds) or returns anything that is not a valid request, the assistant answers "I can't answer that yet." and everything else keeps working.

### Who is asking

Two sign-in systems exist and the assistant accepts both:

- **Timesheet worker:** bearer token, resolved by `Timesheet.routes.current_user` (name, role).
- **Dashboard session:** `access-hub/dashboard_auth.require_dashboard` (named user or shared dashboard password).

The asker is normalised to `Asker{name, role, source}` once, at the router; no unit below reads the request.

## 5. The four lookups

| Lookup | Example | Who may ask | Reads | Answer contains |
|---|---|---|---|---|
| `quote_status` | "status of quote 1570", "quote for Acme", "quote for x@y.com" | dashboard user with access, Admin, Sales | `mirror_store().get_inquiry / get_inquiries`, reminder state, last customer answer | status, quote date, customer, reminder state (on, paused, off, Do Not Contact), customer's last answer and when |
| `clock_hours` | "Chris's clock hours last Friday" | Clock Log view on others (own name: Clock Log view on self) | `clock_events`, `entries`, `_paid_daily` | clock in and out, clocked hours, hours logged that day, paid hours |
| `my_hours` | "how many hours did I work this week" | any signed-in worker, own data only | same | hours per day, week total, paid hours |
| `week_report` | "report for this week" | Time Log "view others" (Admin, Supervisor, Accountant by default) | `/timesheets/summary` logic, `/reminders/summary` logic | per worker logged, clocked, paid; week totals; time off; quotes by status |

### Permission rules

- Timesheet data goes through `Timesheet.access.can_view(conn, employee, role, resource, others=..., week=...)`. Roles, role defaults from Access and per-worker overrides all apply, so a change made in the dashboard changes the assistant too.
- A past-week question follows "View previous weeks".
- A worker asking for another person's hours gets: "You don't have access to other people's clock records." No hours are shown.
- A worker asking about a quote gets: "Quote questions are available to office staff." It does not say whether the quote exists.
- `guard` runs before `lookups`; a refused request reads no data.

## 6. Questions, names and dates

- **Pattern matcher:** English patterns per lookup for the quote number, e-mail address, customer or person name and date. Dates: today, yesterday, "last Friday", "this week", "last week", exact dates ("30 Oct", "2026-10-30").
- **Model fallback:** receives the question and the list of lookups; must return one line of JSON matching the `Request` schema. Anything else is discarded. Model size is chosen by scoring candidates (3B vs 7B) on the question set on the developer laptop; the smallest that parses correctly wins.
- **Always echo the understood date** ("Fri 30 Oct 2026") so a misreading is visible.
- Future dates and unclear dates ("a while ago") get a question back, not a guess.

## 7. Fixed replies for the edge cases

| Situation | Reply |
|---|---|
| Several people or quotes match | "Which one?" with options (quote number, date, job; or the full names) |
| No match | "I couldn't find a quote for 'Acme'. Try the quote number or the customer's e-mail." |
| No clock record that day | "Chris has no clock record on Fri 30 Oct." A punch with nothing logged is shown as it is. |
| Not understood / model off | "I can't answer that yet." plus example questions |
| Refused | the fixed messages in section 5 |
| Mirror data older than the Access refresh interval | answer still given, with "as of HH:MM" |

## 8. The screen

- A floating button opens a chat box on `dashboard.html` and `timesheet.html` (shared snippet and script in `access-hub/static`, so both pages stay in step).
- Shows question, answer, source line and a "wrong answer?" button that flags the log row.
- No history kept in the browser beyond the open panel; each question stands alone.

## 9. Privacy, log and switches

- No data leaves the Hub PC.
- Audit log table `assistant_log` (time, asker, source, question, lookup, arguments, answer, refused yes/no, flagged yes/no). Admin-only view, purged after 90 days by default (setting).
- Two settings: `assistant_enabled` (off hides the chat box and the route returns 404) and `assistant_model_enabled` (off leaves the matcher working).

## 10. Testing

1. **Permission matrix** (most important): every lookup against every role (Employee, Supervisor, Accountant, Sales, Data Entry, Admin) and a dashboard session, including a per-worker override and a past-week request. A refused request must read no data (asserted with a spy on the lookup).
2. **Question set** of about 60 phrasings, each with its expected lookup and arguments, run against the matcher in the normal suite with the model stubbed.
3. **Model scoring script** (not in the normal suite) runs the same set against a real local model and reports accuracy and latency per model size.
4. **Dates and names:** week boundaries (Sunday start), "last Friday" on every weekday, two people with one first name, no record, a person with no clock-out.
5. **Answer templates:** exact expected text for each lookup, including numbers rounded as the timesheet shows them.
6. **Failure paths:** model off, timeout, invalid model output, mirror unavailable.

## 11. Packaging and rollout

- Ships in a normal module update (new package, router, snippet, two settings, one table created at start-up). No Access change.
- The local model runner and the chosen model file are installed separately on the client PC, by us, and are optional: without them the matcher still serves the common phrasings.
- Rollout order: build and test on the developer laptop, show the client on the dev data, then enable on the client PC with the model off first, and the model on after a trial.

## 12. Risks and how the design answers them

| Risk | Answer |
|---|---|
| Wrong number shown | Numbers come only from lookups through templates; the model never writes them. |
| Data shown to the wrong person | `guard` before data read; permission matrix test. |
| Misread question | Understood date and name echoed back; ambiguity gets a question; "wrong answer?" flag and log. |
| Model too slow on the client PC | Most questions never reach the model; 20-second timeout; model can be switched off. |
| Scope creep ("answer anything") | A fixed list of supported questions; anything else is refused politely. New modules add lookups one at a time. |

## 13. No regression to the existing Hub (requirement)

The assistant must not degrade the Hub's current performance, efficiency or reliability.

- **Isolation:** new package and router only; no change to existing routes, tables or columns; no writes to timesheet or quote data. The package is imported behind a guard: if it fails, the Hub starts normally and the chat box is hidden. `assistant_enabled` off means it does nothing.
- **Reads only the Hub's cache** (`timesheet.db` read paths, the mirror store). It never queries Access directly and adds no load on the Access database.
- **Own log file** (`assistant.db`), so no write contention with timesheet or queue data.
- **Model is a separate process** reached over 127.0.0.1, called only when the matcher fails. Controls: one model run at a time with a short queue, a per-user rate limit, a cap on the model's CPU threads, a 20-second timeout, and unloading from memory after idle minutes. The route does not block the Hub's request threads while waiting on the model (bounded worker pool for assistant requests).
- **Page cost:** the chat script loads only when the chat button is clicked.
- **Acceptance gates before any release:**
  1. The existing Hub and Timesheet test suites pass unchanged.
  2. A fixed set of existing endpoints is timed before and after, with the assistant off, on, and under model load. A noticeable slowdown blocks the release; the model then stays off by default on that machine.
  3. The lookups are timed on realistic volume (a full year of timesheets, thousands of quotes) and stay within an agreed limit (default: matcher-only answers under 1 second).

## 14. Later versions (not committed)

- Version 2: company documents (policies, how-to), searched from an index rebuilt whenever a document is added.
- Per module: a few lookups each as modules ship; each needs its permission rule and its tests.
- Optional per-role "Quotes" row in the Access permission grid.
- Follow-up questions and the phone app.
