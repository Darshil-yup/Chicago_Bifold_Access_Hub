# Access Hub Manager

`AccessHub-Manager.exe` is a windowed program that replaces the black command-line windows used for the Access Hub update, the data merge and the follow-up keys. It is one window with three screens:

- **Update**: shows the update package and whether it can be applied, runs the update with a progress bar and steps, and ends on a plain success or failure screen. Success offers **Open dashboard**; failure offers **Copy details** for support. It works when started from a network drive.
- **Merge data**: checks the main database, previews what the merge would copy (tables and counts), lists workers that could not be linked to a person and lets you pick the contact for each (this writes `incoming\employee-map.csv`), then applies the merge after confirmation. It also runs the check and tidy steps and opens the reports folder.
- **Follow-up keys**: asks for `FOLLOWUP_SECRET` and `FOLLOWUP_PULL_KEY`, writes them to `hub.env` (the old file is kept as `hub.env.bak`) and restarts the Hub service. The saved values are never shown again.

The window is a small Python program (`hub_manager` package) with an HTML page in `hub_manager\ui`. The work is done by the existing engines (`hub_update` for the update, `merge_databases` for the merge), not by new code.

## Run from source

```
.venv\Scripts\python.exe deploy\manager\run_manager.py
```

Optional flags (also used by the program itself):

- `--screen update|merge|keys` opens on that screen.
- `--apply <package>` applies that update package straight away (used for the elevated restart).
- `--selftest` checks that the program's parts are present (UI files, update and merge engines, pyodbc, pywebview) and prints a JSON line; it does not open a window.

## Tests

```
.venv\Scripts\python.exe -m pytest deploy\manager\tests deploy\installer\hub_update -q
```


## Build

```
deploy\manager\build.ps1
```

This builds `dist\AccessHub-Manager.exe` (one file) with PyInstaller using `manager.spec`. Run it from any folder.

## Elevation and mapped drives

The program starts without administrator rights, because a mapped drive such as `Z:` is not visible to an elevated process. Before asking for administrator rights it copies the update package (and its checksum file) to a local folder under `C:\Users\Public\AccessHubUpdate` and verifies the copy. The merge converts a mapped drive path to its network (UNC) path before use. Each step that needs administrator rights (the update, the keys) asks for it once, at that step, and the program then restarts itself elevated with the work to do.

## WebView2 fallback

The window uses Microsoft Edge WebView2. If WebView2 is not installed on the PC, or if pywebview fails to import or start, the program opens a plain window with a log and an **Update now** button instead. It can still run the update. The plain window shows only the Update screen: with `--screen merge` or `--screen keys` it still shows the Update screen, so the merge and keys screens need the full window.

## Packaging

The Manager exe is built to `dist\AccessHub-Manager.exe` by `deploy\manager\build.ps1` and is NOT copied into any update folder yet. `.claude/build_client_folder.py` will be extended to include it. Nothing is packaged or delivered unless the owner asks.
