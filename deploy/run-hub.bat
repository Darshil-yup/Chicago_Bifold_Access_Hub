@echo off
REM ===========================================================================
REM  Access Hub - production launcher
REM  Edit the SET lines below, then either double-click this file to run the
REM  Hub in a console, or point a Windows service (see install-service.ps1)
REM  at it.
REM
REM  SECRETS: do NOT put the dashboard password in this file - it is tracked in
REM  git. Put it (and any machine-specific override) in deploy\hub.local.bat,
REM  which is git-ignored. This launcher calls it automatically if it exists.
REM  See deploy\hub.local.bat.example for the template.
REM
REM  IMPORTANT: --workers 1. The mirror-refresh and auto-sync loops and the
REM  SQLite queue are per-process; more than one worker means duplicate sync
REM  loops racing each other.
REM ===========================================================================

cd /d "%~dp0..\access-hub"

REM --- required -------------------------------------------------------------
set ACCESS_DB_PATH=Z:\Database\DBMS_be.accdb

REM  DASHBOARD_PASSWORD is intentionally NOT set here. Set it in
REM  deploy\hub.local.bat. Leaving it unset means an OPEN operations console:
REM  anyone who can reach port 8000 can retry/discard/edit queued transactions.
set DASHBOARD_PASSWORD=

REM --- automatic sync -----------------------------------------------------
set AUTO_SYNC_ENABLED=1
set AUTO_SYNC_SECONDS=15
set SYNC_MAX_ATTEMPTS=8

REM --- read mirror ------------------------------------------------------
set MIRROR_REFRESH_SECONDS=600
REM  Primary part pictures: flat folder of "<CBFPartNumber>.jpg".
REM  (PART_DOC_BASE_DIR below is the SEPARATE root for T_PartDocAttachments -
REM   do not point PART_IMAGE_BASE_DIR at it, part thumbnails go blank.)
set PART_IMAGE_BASE_DIR=Z:\Database\Part Images
set PART_DOC_BASE_DIR=Z:\Database\Documnts\Part

REM --- logging ----------------------------------------------------------
set LOG_DIR=%~dp0..\access-hub\logs
set LOG_LEVEL=INFO

REM --- optional ---------------------------------------------------------
REM set DASHBOARD_IP_ALLOWLIST=192.168.31.10,192.168.31.11
REM set CORS_ALLOW_ORIGINS=*

REM ===========================================================================
REM  Machine-local overrides + secrets (git-ignored). Loaded last so it wins.
REM ===========================================================================
if exist "%~dp0hub.local.bat" call "%~dp0hub.local.bat"

REM ===========================================================================
REM  Pre-flight: refuse to start unprotected or misconfigured.
REM ===========================================================================
if "%DASHBOARD_PASSWORD%"=="CHANGE-ME-BEFORE-DEPLOY" (
  echo.
  echo  [FATAL] DASHBOARD_PASSWORD is still the placeholder.
  echo          Set it in deploy\hub.local.bat  ^(copy hub.local.bat.example^).
  echo.
  exit /b 1
)
if "%DASHBOARD_PASSWORD%"=="" (
  echo.
  echo  [FATAL] DASHBOARD_PASSWORD is empty - the console would be unprotected.
  echo          Set it in deploy\hub.local.bat  ^(copy hub.local.bat.example^).
  echo.
  exit /b 1
)
if not exist "%ACCESS_DB_PATH%" (
  echo.
  echo  [FATAL] ACCESS_DB_PATH not reachable: %ACCESS_DB_PATH%
  echo          Is the Z: share mounted for the account running this service?
  echo.
  exit /b 1
)
if not exist "%PART_IMAGE_BASE_DIR%" (
  echo  [WARN]  PART_IMAGE_BASE_DIR not reachable: %PART_IMAGE_BASE_DIR%
  echo          Part thumbnails will 404. Continuing anyway.
)

set HUB_PY=python
if exist "%~dp0..\.venv\Scripts\python.exe" set HUB_PY=%~dp0..\.venv\Scripts\python.exe
"%HUB_PY%" -m uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
