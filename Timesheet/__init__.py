"""
CBF Timesheet — the weekly time-tracking app, as a Hub module.

Replaces `CBF Timesheet_20260711_2.xlsm`, a macro-driven shared workbook that
only one person could have open at a time and that stored its 4-digit PINs in
plaintext on a hidden sheet. Everything here is self-contained: the Hub mounts
`routes.router` and serves `/timesheet`, and nothing outside this folder holds
timesheet state.

See README.md for the two-line wiring into access-hub/main.py.
"""
