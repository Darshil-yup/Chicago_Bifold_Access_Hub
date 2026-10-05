# Chicago BiFold — UI Review (Access Hub + Timesheet)

**Audited:** 2026-09-22
**Baseline:** Abstract 6-pillar standards (no UI-SPEC.md exists — both apps were built outside GSD tracking)
**Screenshots:** not captured (no dev server running) — this is a code-only audit
**Registry audit:** not applicable (no `components.json`, no shadcn, no third-party registries)

**Subjects**
- **Access Hub** — `access-hub/templates/dashboard.html` (2,517 lines, owner/admin console)
- **Timesheet** — `Timesheet/templates/timesheet.html` (1,723 lines, worker-facing shop-floor app)
- Supporting: `access-hub/templates/_hubnav.html`, `access-hub/static/hub.css`

**Finding classification used throughout**
- `(a) DEFECT` — an outright bug: something is wrong, breaks, lies, or loses work
- `(b) POLISH` — responsiveness / consistency / friendliness improvement, nothing is broken

---

## Pillar Scores

| Pillar | Score | Key Finding |
|--------|-------|-------------|
| 1. Copywriting | 2/4 | Same reports carry different column names/order in the two apps; two states display text that is factually false |
| 2. Visuals | 2/4 | Users module has no section header and renders its title in forced ALL-CAPS; one unstyled browser-default button ships in the Hub; the worker grid's sticky table header is painted over by the app bar |
| 3. Color | 2/4 | The "hardcoded colour" cleanup is incomplete — 14 raw hexes in the Timesheet's two newest modals are literal copies of existing tokens; two off-palette purples and two rival ambers |
| 4. Typography | 2/4 | 15 distinct font sizes in the Hub / 12 in Timesheet, mixing px and rem; `font-weight:650` collapses to 700 on the shop's actual Windows font, silently erasing an intended hierarchy level |
| 5. Spacing | 2/4 | No spacing scale exists — 41 distinct padding tuples and 14 gap values in the Hub alone; 137 inline `style=` attributes carry most of it |
| 6. Experience Design | 1/4 | Four task-breaking defects: unreachable validation text, silent loss of a typed week, unguarded double-punch, and an Approve that can silently no-op |

**Overall: 11/24**

---

## Top 3 Priority Fixes

1. **(a) DEFECT — Timesheet: the validation message is scrolled off-screen, right next to the column that was pinned to fix exactly this.**
   `Timesheet/templates/timesheet.html:150` (`#grid .msg`), `:159-165` (sticky rule), `:990`, `:1079`.
   The sticky-right-column fix pinned `td:last-child` (the ✕ button). The `.msg` cell — the one that says *why* a row is bad ("Duplicate entry", "Select a service item", "Tuesday totals 26 hours") — is `td:nth-last-child(2)` and is **not** pinned. The grid is ~1,000px wide (`.job` 230px + `.item` 170px + `.notes` 150px + 7 × 64px day inputs + total + msg 130px), so on any laptop or the phones the Hub's QR onboarding points at this screen, the worker sees the row turn pink with a red left edge, reads *"Fix the highlighted rows before saving."* (`:1079`), and has no visible reason anywhere on screen.
   **Fix:** extend the sticky treatment to the last *two* columns — `#grid th:nth-last-child(-n+2), #grid td:nth-last-child(-n+2) { position:sticky; background:var(--card); }` with `right:0` on the action cell and `right:<action-width>` on `.msg` — or move `.msg` text into the pinned action cell / into the row-number cell at `:929`.

2. **(a) DEFECT — Timesheet: a typed week is discarded silently by week navigation.**
   `Timesheet/templates/timesheet.html:835-838` (`shiftWeek`), `:1670` (`#btnToday`), `:804` (admin `empPicker` change) → all call `loadWeek()`, which overwrites `state.rows` from the server at `:846`. Grep confirms **zero** occurrences of `beforeunload`, `dirty`, or `unsaved` in the file. A worker who fills out a week and taps `←` to check last week loses the lot with no warning and no undo. On a shared shop terminal this is the single most expensive interaction in the product.
   **Fix:** track a dirty flag (set it in the `oninput`/`onchange` handlers at `:974`, `:984-985`, and in `addRow`; clear it in `saveWeek`'s success path at `:1096`). Guard `shiftWeek` / `#btnToday` / `empPicker` behind an in-page confirm (not `confirm()` — the app already rejected blocking dialogs at `:1606`), and register a `beforeunload` handler while dirty. Surface it visually too: the Save button should read "Save timesheet •" or the header should show "Unsaved changes".

3. **(a) DEFECT — Access Hub: Approve / Decline on a change request can silently do nothing.**
   `access-hub/templates/dashboard.html:2480-2486`. Both actions gate on `prompt()` and bail on `if (note === null) return;`. In any browser where dialogs are suppressed — or simply when the owner presses Escape on what reads as an optional field — the button click is swallowed with no feedback at all. The Timesheet app already diagnosed and removed this exact pattern, and the reasoning is written down in this very codebase at `Timesheet/templates/timesheet.html:1290-1294`: *"Both blocked the page, and where dialogs are suppressed the whole feature silently did nothing."* The fix was applied to one app and never backported. The same file also still uses `confirm()` ×4 (`:1308`, `:1590-1592`) and `alert()` ×6 (`:1312`, `:1600`, `:2179`, `:2239`, `:2496`, `:2504`).
   **Fix:** replace the approve/decline `prompt()` with a small modal — the Hub already has four of them (`#user-modal-bg`, `#clock-modal-bg`, `#entry-modal-bg`, `#modal-bg`) to copy. Replace `alert()` with the existing `.banner` / `.m-err` surfaces.

---

## Detailed Findings

### Pillar 1: Copywriting (2/4)

**(a) DEFECT — the two apps disagree on the column names, column order and column set of the same report.**
The Hub's Job hours table — `access-hub/templates/dashboard.html:605-607` — reads `Priority | Customer | Job | Status | Panels | Used h | Target h | h/panel`.
The Timesheet's Job hours table — `Timesheet/templates/timesheet.html:1515-1527` — reads `Pri | Customer | Job | Status | Panels | Target | Used | Ratio | Hrs/panel` **plus a column per service task**.
So: `Priority`/`Pri`, `h/panel`/`Hrs/panel`, `Used h`/`Used`; Used and Target are in **opposite order**; and the Hub is missing the `Ratio` column and the task breakdown entirely. This matters because the comment at `dashboard.html:523-526` explicitly promises these views *"can never drift from what that app's own admin view shows"* — they already have. Employee hours drifts the same way: the Hub stops at `Proj %` (`dashboard.html:628-631`), the Timesheet adds `Over % | Train % | PTO %` (`timesheet.html:1587-1589`).
**Fix:** pick one column contract per report and use it verbatim in both files.

**(a) DEFECT — the empty state lies when a filter or search matches nothing.**
`dashboard.html:1084` sets `#empty` from the *filtered* list, but `#empty` reads **"Queue is clear — nothing pending or parked."** (`:497`). Click the `Needs review` chip on a queue full of pending rows, or type a non-matching string into the search box at `:479`, and the console asserts the queue is clear when it is not.
**Fix:** two messages. Keep the current text only when `state.items.length === 0`; otherwise show "No transactions match this filter." with a "Clear filters" action.

**(a) DEFECT — the Overview hint is out of date with the navigation.**
`dashboard.html:461-465` tells the owner to pick *"Queue, Timesheets, Clock, Inventory or Users"*. The nav has had a seventh entry since `_hubnav.html:37` — **Notifications** — and `HASH_TO_SECTION` at `dashboard.html:2293-2296` routes it. A module that holds worker change requests waiting on the owner is the one omitted from the only on-page signpost.

**(a) DEFECT (minor) — "All" means two different things.**
The Hub's weeks-back selector uses `value="9999"` for `All` (`dashboard.html:623`); the Timesheet's identical control uses `value="200"` (`timesheet.html:417`). The same word truncates history in one app and not the other.

**(b) POLISH — the Hub leans on bare "Save" where the Timesheet uses real verbs.**
`dashboard.html:868` (`u-save`), `:902` (`ce-save`), `:932` (`te-save`), `:803` (app-url) all read just **Save**. The Timesheet app is consistently better here: *Save timesheet* (`timesheet.html:353`), *Submit change request* (`:925`), *Change PIN* (`:576`), *Unlock* (`:595`), *Recall* (`:451`), *Submit request* (`:529`). The Hub's own `Save & requeue` (`:948`) proves the pattern is known.
**Fix:** "Save user", "Save clock event", "Save line", "Save worker app address".

**(b) POLISH — three worker-facing report tables fall through to a generic empty state.**
`timesheet.html:1486` defaults to **"Nothing to show yet."** and `loadJobs` (`:1529`), `loadPeople` (`:1591`) and `loadStatus` (`:1603`) all call `tableFrom` without an `empty` override. Only `loadJobEmployees` passes a specific one (`:1549`, "No time logged against this job."). A new employee opening *My hours* gets the vaguest sentence in the product.

**Credit where due:** most empty and error copy in both apps is genuinely good and specific — "Queue is clear — nothing pending or parked.", "No punches recorded for this range.", "User management needs a Hub restart to become available." (`dashboard.html:1496`), "Changes to this past week will be submitted for admin approval, not saved directly." (`timesheet.html:860`). The score is 2 because of the drift and the two false states, not because the writing is careless.

---

### Pillar 2: Visuals (2/4)

**(a) DEFECT — an unstyled browser-default button ships in the Users module.**
`dashboard.html:803`: `<button id="app-url-save" type="button">Save</button>` — no `class` at all. It sits directly beside `.btn`-styled siblings (`Refresh`, `Export CSV`, `+ Add user` at `:761-763`) and renders as a grey OS-default control.
**Fix:** `class="btn sm"`.

**(a) DEFECT — the Timesheet's sticky table header is painted over by the app bar.**
`timesheet.html:123-125` sets `thead th { position:sticky; top:0; z-index:2 }`. The app bar at `:44` is `position:sticky; top:0; z-index:20` with an opaque `var(--card)` background and a 60px height (`:45`). The header therefore sticks *behind* the bar and is never visible. Scrolling a 26-week Employee hours table or a long week, the worker loses the day-column labels entirely.
**Fix:** `thead th { top:60px; }` (and `top:52px` inside the `max-width:720px` block if the bar ever shortens there). Note the Hub has the mirror-image problem: `dashboard.html:213-217` gives `thead th` **no** sticky treatment at all, so its long tables lose their headers too.

**(b) POLISH — the Users module is the only one with no section header, and its title shouts.**
Every other detail section opens with a `.sec-head` carrying an `<h2>` in sentence case at `.95rem` plus an explanatory `.note` and a source tag — Queue `:468-472`, Timesheets `:516-520`, Clock `:655-659`, Inventory `:695-699`, Notifications `:727-731`. The Users section (`:752-810`) has none; it jumps straight into a panel whose `<h2>` is caught by `.panel h2 { text-transform:uppercase; font-size:12px; letter-spacing:.06em }` (`:252-254`), so the 44-character sentence *"App users — who can sign in on a device"* renders as tiny letterspaced ALL-CAPS. `:200-201` already acknowledges the problem in a comment while working around it for the source tag.
**Fix:** give Users a `.sec-head` like its siblings and let the panel `<h2>` be a short label.

**(b) POLISH — icon-only controls have `title` but no accessible name.**
`timesheet.html:321` (`←`), `:326` (`→`), `:999` (`✕` delete row) and `dashboard.html:1141` (`▾`/`▸` run caret) rely on `title` alone. `title` does not reliably produce an accessible name and never appears on touch. The Hub has 6 `aria-*` attributes total, the Timesheet 11.
**Fix:** add `aria-label` alongside each `title`.

**(b) POLISH — the visual system is half in CSS and half in markup.**
137 inline `style="` attributes in `dashboard.html`, 54 in `timesheet.html`. Several are whole component styles written twice: `timesheet.html:563-574` and `:589-593` restate `.modal label` and `.modal input` (`:183-187`) verbatim for the PIN and Admin modals, so those two dialogs will not follow when the shared rule changes.

**(b) POLISH — the two apps use different content widths.** `dashboard.html:37` `.wrap { max-width:1240px }` vs `timesheet.html:38` `max-width:1320px`; `hub.css:45` pins the shared nav at 1240px. Moving between the apps shifts the whole layout 80px.

---

### Pillar 3: Color (2/4)

*Checked specifically for the known "hardcoded colours outside `:root`" issue. It is not fully fixed.*

**(a) DEFECT — the Timesheet's two newest modals hardcode four existing tokens, 14 times.**
`timesheet.html:1174`, `:1175`, `:1176`, `:1178`, `:1180`, `:1266`, `:1269`, `:1273`, `:1277`, `:1281` emit `color:#5a6b84`, `color:#8b9aaf` and `border-top:1px solid #e4e9f0` from JavaScript template strings, and `:513` sets `background:#f7f9fc` in markup. Those are character-for-character the values of `--muted` (`:19`), `--faint` (`:19`), `--border` (`:18`) and `--sunken` (`:17`). The change-request modal and the my-requests modal are the only two surfaces in either app that would not follow a theme change — exactly the failure mode the recent cleanup targeted, in the code added after it.
**Fix:** `var(--muted)`, `var(--faint)`, `var(--border)`, `var(--sunken)`.

**(a) DEFECT — the Hub sets success/error colour as raw hex from JS.**
`dashboard.html:836` `msg.style.color = '#046C4E'` and `:840` `msg.style.color = '#B42318'` — literal copies of `--ok` and `--bad` (`:17`, `:19`). The neighbouring line `:821` does it correctly with `var(--muted, #5a6b84)`, so the file is inconsistent with itself three lines apart.

**(b) POLISH — two role pills introduce hues that exist nowhere else in the palette.**
`dashboard.html:353` `color:#4c1d95` (developer) and `:356` `color:#6b21a8` (dataentry) are purples. The declared palette is brand blue, brand red, ok green, warn amber, bad red — no purple. They are also the only two role pills not built from tokens (`admin`/`sales`/`accountant` at `:352`, `:354`, `:355` correctly derive from `--brand`/`--ok`/`--warn`).

**(b) POLISH — two competing ambers mean "pay attention".**
`--warn: #B54708` (a brown-amber, used for the status band, `.btn.warn`, `.schip.needs_review`, `td.short`) vs `#F79009` (a bright amber) used for the count badge in `timesheet.html:93` and again in `hub.css:75`. Neither amber is derived from the other, and `#F79009` is hardcoded in both places rather than tokenised.

**(b) POLISH — one chip style carries four unrelated meanings.**
`.schip.needs_review` (`dashboard.html:233`) is reused for *"not linked"* (`:1765`, `:2055`), *"still open"* (`:1804`), *"disabled"* user (`:1423`) and the actual needs-review queue status. The owner cannot learn "amber chip means X" because it means four things.

**(b) POLISH — the token block is triplicated and already drifting.**
Identical `:root` blocks in `hub.css:15-26`, `dashboard.html:12-24` and `timesheet.html:15-26`. They are already out of sync: `--mono` exists only in `dashboard.html` (used 6× there, absent from the Timesheet which has no monospace at all), `--nav-on`/`--nav-off` only in `hub.css`, `--shadow-lg` absent from `hub.css`. The duplication is deliberate and documented (`hub.css:6-9`) — but nothing enforces it, and it has already slipped.

---

### Pillar 4: Typography (4 → scored 2/4)

**Measured distribution — Access Hub (`dashboard.html`), 15 distinct sizes:**

```
18× 12.5px   11× 12px     7× 13px     6× 11.5px    5× 11px
 3× 10.5px    3× .9rem    2× 1.02rem  1× 14px      1× 10px
 1× 9px       1× 1.85rem  1× 1.55rem  1× 1.05rem   1× .95rem
```

**Measured distribution — Timesheet (`timesheet.html`), 12 distinct sizes:**

```
10× 11.5px    7× 13px     7× 12.5px   5× 12px      4× 11px
 3× 10.5px    2× 14px     2× 1.05rem  1× 18px      1× 15px
 1× 1.02rem   1× .9rem
```

**(b) POLISH — the scale has sub-perceptual steps and mixes two units.**
`10px / 10.5px / 11px / 11.5px / 12px / 12.5px / 13px / 14px` is eight steps inside a 4px range. The difference between `11.5px` and `12px` is invisible to a user and expensive to maintain. Body copy is simultaneously expressed as `14px` (`dashboard.html:33`), `.9rem` (`:60`, `:77`, `:81`) and `.95rem` (`:187`) — with a 14px root, `.9rem` *is* 12.6px and `.95rem` *is* 13.3px, so four "same-ish" sizes are really four different sizes.
**Fix:** collapse to six steps — 11 / 12 / 13 / 14 / 18 / 26px — and express them all in one unit.

**(a) DEFECT — `font-weight:650` does nothing on the shop's actual font.**
Both files declare `font-family: -apple-system, "Segoe UI", Roboto, ...` (`dashboard.html:32`, `timesheet.html:33`). On the Windows terminals this system actually runs on, the resolved face is **Segoe UI**, which ships Regular/Semibold/Bold — no 650 face and no variable axis. CSS `650` rounds to the nearest available, i.e. 700. So `.appbar h1` (650, `dashboard.html:60`), `.sec-head h2` (650, `:187`), `.stat-k` (650, `:105`), `.modal h3` (650, `:311`), `.role-pill` (650, `:349`), `.panel.panel--users td:first-child` (650, `:360`) and the Timesheet's `.appbar h1` / `.seg button` / `.fact-k` (`:52`, `:191`, `:114`) all render identically to the 9 elements set to `700`. An entire intended tier of hierarchy is invisible on the target platform.
**Fix:** use 600 where a step below bold is intended, 700 where bold is.

Weight distribution: Hub `600×12, 700×9, 650×6, 800×2, 500×1`; Timesheet `700×15, 600×9, 650×3, 800×2, 500×1`. Five declared weights, three of which are visually indistinguishable in practice.

---

### Pillar 5: Spacing (2/4)

**(b) POLISH — there is no spacing scale.**
`dashboard.html` uses **41 distinct `padding` tuples** and **14 distinct `gap` values**. The union of values in play: `1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 20, 22, 26, 28, 40, 56, 72px`. Adjacent, functionally identical controls use different numbers — `.chip` is `7px 13px` (`:151`), `.btn` is `8px 15px` (`:167`), `.btn.sm` is `5px 10px` (`:176`), the inline date inputs are `5px 8px` (`:557`, `:559`, `:669`, `:671`), the inline selects are `6px 10px` (`:541`, `:665`, `:705`) — five different control paddings in one toolbar row, so nothing bottom-aligns cleanly.
`timesheet.html` is tighter but still 26 distinct paddings and 8 gaps, including the odd-number one-offs `7px 9px` (`:121`), `6px 7px` (`:134`), `9px 11px` (`:523`), `10px 11px` (`:178`, `:186`, `:567`, `:573`, `:592`).
**Fix:** declare a scale (`--s1:4px … --s6:24px`), snap every value to it, and give the shared controls one padding each.

**(b) POLISH — most spacing is inline, so none of it is centrally changeable.**
137 inline `style=` attributes in the Hub. `:554`, `:562`, `:576` and the whole payroll-export bar are styled entirely in markup, including `padding:10px`, `gap:8px`, `border-radius:9px` — a radius that matches neither `--r` (10px) nor the `.btn`/`.chip` radii (7px).

**(b) POLISH — three copies of the same modal field spacing.**
`timesheet.html:183-187` defines `.modal label` / `.modal input`; `:563-574` (PIN modal) and `:589-593` (Admin modal) restate the identical `padding:10px 11px; border-radius:8px; margin-bottom:5px` inline instead of using the class.

**(b) POLISH — border-radius is as unscaled as padding.** In `dashboard.html` alone: `4px` (`:205`), `5px` (`:229`), `6px` (`:67`, `:72`, `:142`), `7px` (`:151`, `:157`, `:166`), `8px` (`:275`, `:334`), `9px` (`:317`, `:562`), `10px` (`--r`), `14px` (`:306`), `999px` (`:126`). Nine radii for what is visually three shapes.

---

### Pillar 6: Experience Design (1/4)

*Weighted against the stated audiences: a worker on a shared terminal who must always know who is signed in, which week, and whether it saved; and an owner who must be able to tell "broken" from "quiet" at a glance.*

**(a) BLOCKER — the validation reason is off-screen.** See Top Fix #1. `timesheet.html:150`, `:159-165`, `:990`, `:1079`. The worker is told to fix highlighted rows and cannot see what is wrong with them.

**(a) BLOCKER — a typed week is lost silently on any week navigation.** See Top Fix #2. `timesheet.html:835`, `:1670`, `:804`, `:846`. No dirty flag, no confirm, no `beforeunload` — confirmed by grep.

**(a) BLOCKER — clock punches are not protected against double submission.**
`timesheet.html:1372-1398` (`doPunch`, the shared-terminal kiosk path) and `:1419-1436` (`submitSelfPunch`, the in-session modal) never disable their buttons and hold no in-flight flag. `#btnClockIn`/`#btnClockOut` (`:1687-1688`) and `#btnClockModalIn`/`#btnClockModalOut` (`:1651-1652`) can each fire repeatedly while the first request is outstanding. On a shop terminal with a slow link — the single most likely place for an impatient second tap — this writes duplicate punches into the clock log the owner then has to reconcile by hand in the Hub's Clock editor. The same file *does* guard `saveWeek` (`:1081`) and `submitChangeRequests` (`:1216`), so the pattern is understood; it was just not applied to the highest-traffic buttons in the product.
**Fix:** disable both buttons for the duration of the `call()` and restore in a `finally`, matching `saveWeek`.

**(a) BLOCKER — Approve/Decline can silently no-op.** See Top Fix #3. `dashboard.html:2480-2486`.

**(a) DEFECT — nine Hub loaders turn a server error into a blank panel.**
`dashboard.html:1882` (`loadJobHours`), `:1902` (`loadEmployeeHours`), `:1930` (`loadProjectStatus`), `:1798` (`loadClock`), `:1739` (`loadTimesheets`), `:1500` (`loadAppUsers`), `:2045` (payroll totals), `:2436` (`loadNotifications`), `:1354` (`poll`) all `return` on `!r.ok` **before** touching their `*-empty` element, and swallow exceptions in `catch (e) { /* non-fatal */ }`. On failure the table body stays empty and the empty-state div stays `hidden`, so the owner gets a blank rectangle that is indistinguishable from "there is genuinely nothing here". That is precisely the "is this broken or just quiet" question the console exists to answer. The Timesheet app solved this with `reportError()` (`timesheet.html:1608-1623`) — never backported.
**Fix:** on failure, unhide the section's empty element with "Could not load this view — the Hub may be unreachable." plus a Retry.

**(a) DEFECT — the Overview never reports pending change requests.**
`renderHealth()` (`dashboard.html:1019-1065`) branches on `needs_review`, auto-sync + pending, mirror staleness and the Access lock — and nothing else. The four KPI tiles (`:995-1005`) are Needs review / Pending / Workers online / Synced. Pending worker change requests appear **only** as a small amber count on the nav (`_hubnav.html:43`, polled at `dashboard.html:2513`). So the status band can read **"Operational — Queue is draining into Access normally."** while a worker's past-week correction has been waiting for days.
**Fix:** add a fifth condition to `renderHealth` and swap one tile (or add one) for "Requests waiting".

**(b) POLISH — ten wide Hub tables still have the exact horizontal-overflow problem the Timesheet grid was fixed for.**
`.tablewrap { overflow-x:auto }` (`dashboard.html:211`) is applied at `:486`, `:576`, `:585`, `:603`, `:626`, `:641`, `:677`, `:711`, `:740`, `:772` — and **no** sticky column or sticky header exists anywhere in the file. Every one of these puts its action control in the last column: Queue Edit/Retry/Discard (`:1100-1106`), Timesheets *Lines* (`:1776`), Clock *Edit* (`:1813`), Users *Edit / Reset PIN / Force PIN / Disable* — four buttons in one cell (`:1444-1451`), Notifications *Approve / Decline* (`:2400-2403`). Employee hours is nine `white-space:nowrap` columns (`:628-631`) and Notifications is eight (`:743`). The comment at `:369-370` states the owner checks this console from a phone on the shop floor; on a 375px viewport every one of those actions is scrolled off-screen with nothing to indicate it exists.
**Fix:** port the `timesheet.html:159-165` sticky-right-column pattern into `.tablewrap table th:last-child, .tablewrap table td:last-child`, and add `thead th { position:sticky; top:104px }` (appbar 60 + nav 44) for the long reports.

**(b) POLISH — deleting a timesheet row is the only unconfirmed destructive action in either app.**
`timesheet.html:999-1000`: the ✕ handler runs `state.rows.splice(i, 1)` immediately — no confirm, no undo, and the hours are gone from the in-memory week. By contrast the Hub confirms discarding a transaction (`dashboard.html:1308`), disabling a user (`:1590`), re-enabling (`:1591`) and forcing a PIN reset (`:1592`).
**Fix:** either confirm when the row has hours on it, or offer an inline undo.

**(b) POLISH — the Timesheet app has no loading state at all.**
Grep for `Loading|loading` in `timesheet.html` returns zero hits. Clicking *Job hours*, *Employee hours* or *Project status* shows a blank or stale panel until the fetch resolves (`:1631`). The Hub gets this right in four places — `Loading…` (`dashboard.html:1145`), `loading…` (`:1945`), `Refreshing…` (`:1268`), `Saving…` (`:822`) — so once again a solved problem lives in only one of the two apps.

**(b) POLISH — "did it save?" is not durably answerable in the Timesheet app.**
`note("Timesheet saved.", "ok")` (`timesheet.html:1100`) writes into `#weekNotes`, which is wiped by the next `note()` call and cleared outright by `loadWeek()` (`:856` passes `""` for an editable week). There is no persistent "last saved at HH:MM". The Hub has exactly this in its app bar — `Updated <span id="updated">` (`dashboard.html:411`, `:1224`). For a worker on a shared terminal, "has this saved yet" is a first-order question.

**(b) POLISH — the worker app is a phone app by design but has one breakpoint.**
`dashboard.html:784-807` generates a QR and instructs the owner to open the worker app on a phone and *Add to Home Screen*. That worker app declares a single `@media (max-width:720px)` block (`timesheet.html:232-236`) which adjusts only `.wrap` padding, `.appbar .inner` padding and `.facts`. The entry grid keeps `min-width:230px` on Job, `170px` on Service item, `150px` on Notes and 7 × 64px day inputs — roughly 1,000px of content on a 375px screen, with no card/stacked fallback. The Hub, which is the *desktop* surface, has four breakpoints (`:327`, `:371`, `:374`, `:386`). The responsive effort is inverted relative to the audiences.

**(b) POLISH — the shared focus ring never reaches the worker app.**
`hub.css:142-150` scopes the branded `:focus-visible` outline to `.has-hubnav`. `dashboard.html:395` sets `<body class="has-hubnav">`; `timesheet.html:239` is a bare `<body>` (correctly — the module bar is owner-only per `_hubnav.html:16-21`), so it links `hub.css` and gets none of the focus treatment. Worse, `timesheet.html:137-139` sets `outline:none` on the grid's selects and inputs, replacing it with a `box-shadow` on plain `:focus` — so keyboard focus in the most-used control on the shop floor is a soft glow rather than a ring, and the rest of the app falls back to browser defaults.
**Fix:** move the focus-ring block in `hub.css` out of the `.has-hubnav` scope, or add a matching rule to `timesheet.html`.

**Credit where due:** both apps handle a genuinely wide set of states well — optimistic-repaint suppression via a payload signature (`dashboard.html:1377-1384`), lazy section loading (`:2332-2351`), live client validation mirroring the server (`timesheet.html:880-910`), UTC-safe week arithmetic in both (`dashboard.html:1976-1984`, `timesheet.html:665-669`), `sessionStorage` rather than `localStorage` for a shared PC (`timesheet.html:620-626`), and clearing name/PIN after every kiosk punch (`timesheet.html:1393-1397`). The 1/4 reflects four defects that break a user's task, not an absence of care.

---

## Findings Index

| # | App | Pillar | Class | Location |
|---|-----|--------|-------|----------|
| 1 | Timesheet | ED | (a) BLOCKER | `timesheet.html:150,159-165,990,1079` — validation message off-screen |
| 2 | Timesheet | ED | (a) BLOCKER | `timesheet.html:835,804,846,1670` — typed week lost on navigation |
| 3 | Timesheet | ED | (a) BLOCKER | `timesheet.html:1372,1419,1651-1652,1687-1688` — double-punch unguarded |
| 4 | Access Hub | ED | (a) BLOCKER | `dashboard.html:2480-2486` — `prompt()` makes Approve silently no-op |
| 5 | Access Hub | ED | (a) DEFECT | `dashboard.html:1882,1902,1930,1798,1739,1500,2045,2436,1354` — errors render as blank panels |
| 6 | Access Hub | ED | (a) DEFECT | `dashboard.html:1019-1065,995-1005` — Overview ignores pending change requests |
| 7 | Both | Copy | (a) DEFECT | `dashboard.html:605-607,628-631` vs `timesheet.html:1515-1527,1587-1589` — report columns drift |
| 8 | Access Hub | Copy | (a) DEFECT | `dashboard.html:497,1084` — "Queue is clear" shown on an empty filter result |
| 9 | Access Hub | Copy | (a) DEFECT | `dashboard.html:461-465` vs `_hubnav.html:37` — hint omits Notifications |
| 10 | Both | Copy | (a) DEFECT | `dashboard.html:623` vs `timesheet.html:417` — "All" = 9999 vs 200 weeks |
| 11 | Access Hub | Visuals | (a) DEFECT | `dashboard.html:803` — unclassed browser-default Save button |
| 12 | Timesheet | Visuals | (a) DEFECT | `timesheet.html:123-125,44` — sticky thead occluded by sticky appbar |
| 13 | Timesheet | Color | (a) DEFECT | `timesheet.html:1174-1183,1266-1281,513` — 14 hardcoded copies of existing tokens |
| 14 | Access Hub | Color | (a) DEFECT | `dashboard.html:836,840` — raw hex for ok/bad set from JS |
| 15 | Access Hub | ED | (b) POLISH | `dashboard.html:211` + 10 `.tablewrap` sites — no sticky column/header on wide tables |
| 16 | Timesheet | ED | (b) POLISH | `timesheet.html:999-1000` — row delete has no confirmation |
| 17 | Timesheet | ED | (b) POLISH | no `Loading` state anywhere in the file |
| 18 | Timesheet | ED | (b) POLISH | `timesheet.html:1100,856` — no durable "saved" indicator |
| 19 | Timesheet | ED | (b) POLISH | `timesheet.html:232-236` — one breakpoint on a QR-onboarded phone app |
| 20 | Timesheet | ED | (b) POLISH | `hub.css:142-150` vs `timesheet.html:239,137-139` — shared focus ring never applies |
| 21 | Access Hub | Copy | (b) POLISH | `dashboard.html:868,902,932,803` — four bare "Save" labels |
| 22 | Timesheet | Copy | (b) POLISH | `timesheet.html:1486,1529,1591,1603` — generic "Nothing to show yet." |
| 23 | Access Hub | Visuals | (b) POLISH | `dashboard.html:752-810,252-254` — Users has no sec-head, title in ALL-CAPS |
| 24 | Both | Visuals | (b) POLISH | `timesheet.html:321,326,999`, `dashboard.html:1141` — icon-only buttons lack `aria-label` |
| 25 | Both | Visuals | (b) POLISH | 137 + 54 inline `style=` attributes; `timesheet.html:563-593` duplicates `.modal input` |
| 26 | Access Hub | Color | (b) POLISH | `dashboard.html:353,356` — off-palette purples outside `:root` |
| 27 | Both | Color | (b) POLISH | `timesheet.html:93`, `hub.css:75` vs `--warn` — two rival ambers, neither tokenised |
| 28 | Access Hub | Color | (b) POLISH | `dashboard.html:233,1423,1765,1804,2055` — one chip style, four meanings |
| 29 | Both | Color | (b) POLISH | `hub.css:15-26` / `dashboard.html:12-24` / `timesheet.html:15-26` — tokens triplicated and drifting |
| 30 | Both | Type | (a) DEFECT | `font-weight:650` × 9 collapses to 700 on Segoe UI |
| 31 | Both | Type | (b) POLISH | 15 / 12 distinct font sizes, px and rem mixed for the same step |
| 32 | Both | Spacing | (b) POLISH | 41 / 26 distinct padding tuples, 14 / 8 gaps — no scale |
| 33 | Access Hub | Spacing | (b) POLISH | five different control paddings in one toolbar row; nine border-radii |

**Totals: 14 defects (4 blockers), 19 polish items.**

---

## Files Audited

- `D:\project\CHICAGO BIFOLD WEB\access-hub\templates\dashboard.html` (2,517 lines, read in full)
- `D:\project\CHICAGO BIFOLD WEB\Timesheet\templates\timesheet.html` (1,723 lines, read in full)
- `D:\project\CHICAGO BIFOLD WEB\access-hub\templates\_hubnav.html` (53 lines)
- `D:\project\CHICAGO BIFOLD WEB\access-hub\static\hub.css` (153 lines)

**Method:** full read of both application files, plus quantitative extraction of `font-size`, `font-weight`, `padding`, `gap`, hex/rgb literals outside the `:root` token block, `var(--token)` usage counts, inline `style=` counts, `@media` blocks, `aria-*` counts, blocking-dialog usage, and state-handling patterns (`.hidden =`, `disabled`, `catch`, `!r.ok` early return, `length` checks) in the inline `<script>` blocks. No screenshots — no dev server was running and none was started.
