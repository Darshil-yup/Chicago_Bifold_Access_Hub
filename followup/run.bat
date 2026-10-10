@echo off
REM  Starts the customer follow-up page on http://127.0.0.1:8300 (tunnel THIS port, not the Hub's).
REM  It must run on the same PC and with the same settings as the Hub, so answers land in the Hub.
cd /d "%~dp0"
set HUB_RESOURCES_DIR=
"%~dp0..\.venv\Scripts\python.exe" -m uvicorn app:app --app-dir "%~dp0." --host 127.0.0.1 --port 8300
