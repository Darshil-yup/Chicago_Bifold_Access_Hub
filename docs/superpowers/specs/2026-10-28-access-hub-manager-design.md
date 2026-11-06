# Access Hub Manager: a windowed app for updates and helper tools

Date: 2026-10-28. Status: design approved in chat, awaiting review of this written spec.

## Why

The client asked for something more modern than the command-line tools. Today an update runs `Apply-Update.bat` (a black console window), then `hub-update.exe` shows a plain message box. The data merge is `Merge-Databases.exe` (console) and the follow-up keys are `Set-FollowupKeys.bat` (console). The first-time installer (`AccessHub-Setup-x.exe`, Inno Setup) is already a wizard and is out of scope.

## Goal

One double-click app, `AccessHub-Manager.exe`, with three screens: **Update**, **Merge data**, **Follow-up keys**. It is a new front end on the engines that already exist. No engine is rewritten.

## Not in scope

- The first-time installer wizard.
- The Hub dashboard and the worker apps.
- Updating over the internet.
- Languages other than English.

## Architecture

```
AccessHub-Manager.exe  (PyInstaller, one file, asInvoker manifest)
  ui/            HTML + CSS + JS shown in a WebView2 window (pywebview, EdgeChromium backend)
  controller/    Python: the functions the page calls (one per action), progress events, no UI code
  engines/       the existing code, called as libraries
                   hub_update      apply_module() with snapshot and rollback        (deploy/installer/hub_update)
                   merge           merge_databases.run / run_check / run_clean       (deploy/database-changes)
                   keys            read and write hub.env (new, small)
```

- The page talks to the controller through pywebview's `js_api`; the controller pushes progress back with `evaluate_js`. The page holds no business logic.
- Long actions run in a worker thread and report steps (`{step, state, detail}`), so the window never freezes.
- The merge engine's printed report is captured and also parsed into rows for the tables (its report format is already stable and tested); the raw text is kept for "Copy details" and the reports folder.

## Elevation and network drives

Two Windows facts shaped this (both hit the client on 27 Oct):

1. An administrator process does not see mapped drives (Z:). A package or database on Z: is "No such file or directory" to it.
2. Stopping and starting the Hub service needs administrator rights.

Design:
- The app starts **not elevated** so it can read Z: and show the package.
- **Update:** it copies the `.hubpkg` to `%PUBLIC%\AccessHubUpdate`, verifies the copy (SHA-256 against the `.sha256` file), then relaunches itself elevated (`ShellExecute runas`) with `--apply <local copy>`. The elevated instance opens the same window on the progress screen.
- **Merge and keys:** work not elevated. Any path on a mapped drive is converted to its UNC form (`WNetGetConnection`) before it is stored or passed on. If a step needs administrator rights (stopping the Hub, writing `C:\ProgramData\...\hub.env`), the app relaunches elevated for that step only and returns to the screen.

## Screens

### Update
1. Looks for `*.hubpkg` next to the exe. Shows "Installed: X", "This update: Y", the release notes (from the package's README), and any blocker (older than installed, needs a newer base, package checksum wrong).
2. "Update now" asks for confirmation, then shows the steps: check the package, back up, stop the Hub, copy files, start the Hub, check health. The steps are the ones `apply_module` already performs; progress comes from a callback added there (default no-op, so existing callers and tests are untouched).
3. Success: "Hub is running and healthy" and an Open dashboard button. Failure: what failed, whether the previous version was restored, and the log path (`history.log`). A Copy details button copies the text for a support photo.

### Merge data
Four steps in one flow:
1. **Main database**: the path from `destination\where-is-the-main-database.txt` (editable, browse button). Shows file size and whether the Hub or Access is using it.
2. **Files to copy from**: lists `incoming\` (Excel workbook, `timesheet.db`, test copies) with a tick per file.
3. **Preview**: a table per area (weeks, lines, punches, time off, quotes): read, will copy, already there, conflicts, not copied. Unlinked workers are listed with a contact picker (searched in `T_Contacts`); choosing writes `employee-map.csv`. The preview is re-run after a mapping.
4. **Apply**: confirmation, then progress, then the result, the after-check lines, and "Open reports folder". Also buttons **Check main database** (`--check`) and **Tidy project rows** (`--clean`, preview first).

Safety kept from the command line: nothing is written before the confirmation; the engine's backup and "Hub or Access is using it" refusal are unchanged; `--force` is not offered.

### Follow-up keys
Two fields (FOLLOWUP_SECRET, FOLLOWUP_PULL_KEY), pasted values are trimmed and must be at least 32 characters with no spaces. "Save and restart the Hub" copies `hub.env` to `hub.env.bak`, replaces the two lines, restarts the service, waits for `/health`. Shows whether keys are currently set (never their values).

## Look

Chicago BiFold logo and the dashboard's colours and font; light and dark theme following Windows. One window, left menu with the three screens, cards for content. Errors are plain sentences, never a stack trace (the trace is behind Copy details).

## Errors and fallbacks

- **WebView2 missing:** detected at start. The app offers to run Microsoft's bootstrapper (bundled, small) and, if that is refused or fails, falls back to a plain windowed mode that shows only the Update screen with a text log, so an update is never blocked by the new UI.
- Any exception in a controller action returns `{ok:false, message, details}`; the page shows it and stays usable.
- The existing rollback in `hub_update` is the safety net for the update; the app adds no second rollback.

## Testing

- Controller functions unit-tested without a window (version comparison, local-copy rule, UNC conversion, hub.env editing, merge report parsing, progress events from a fake `apply_module`).
- The existing suites for `hub_update` and the merge engine stay as they are and must still pass.
- A sandbox run of the **built exe** in the same style as `pkg_*_smoke.py`: update from a fake install, merge preview on copies, keys written to a temp `hub.env`. The window itself is checked with the browser tools against the UI served from a local page, plus a manual pass on a real Windows 10 PC.
- Elevation and mapped-drive behaviour cannot be fully automated; they are on a manual checklist for the client PC.

## Build and packaging

- New folder `deploy/manager/` (ui, controller, build script). `pywebview` added to the build requirements.
- The Manager is built into the update folder as `AccessHub-Manager.exe`. `Apply-Update.bat`, `Merge-Databases.exe` and `Set-FollowupKeys.bat` stay in the folder for one release as a fallback, then are removed.
- Nothing is packaged or delivered until the owner asks.

## Risks

| Risk | Mitigation |
|---|---|
| WebView2 missing on a client PC | Bootstrapper, then plain-window fallback for Update |
| PyInstaller exe flagged by antivirus | One-file exe of a pattern the client already runs (`hub-update.exe`, `Merge-Databases.exe`); sign later if needed |
| Elevation prompt twice | One UAC prompt per action that needs it; copy and checks done before it |
| Merge report parsing drifts | The raw text is always shown; parsing is covered by tests on real reports |

## Open questions

None blocking. Later: code-signing the exe, and whether the first-time installer should adopt the same look.
