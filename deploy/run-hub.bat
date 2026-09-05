@echo off
REM ===========================================================================
REM  Access Hub - production launcher
REM  Edit the SET lines below, then either double-click this file to run the
REM  Hub in a console, or point a Windows service (see install-service.ps1)
REM  at it.
REM
REM  IMPORTANT: --workers 1. The mirror-refresh and auto-sync loops and the
REM  SQLite queue are per-process; more than one worker means duplicate sync
REM  loops racing each other.
REM ===========================================================================

cd /d "%~dp0..\access-hub"

REM --- required -------------------------------------------------------------
set ACCESS_DB_PATH=Z:\Database\DBMS_be.accdb

REM  Set a real password before deploying. Leaving the placeholder (or unset)
REM  means an OPEN operations console: anyone who can reach port 8000 can
REM  retry/discard/edit queued transactions and force a mirror refresh.
set DASHBOARD_PASSWORD=CHANGE-ME-BEFORE-DEPLOY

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
REM  Pre-flight: refuse to start unprotected or misconfigured.
REM ===========================================================================
if "%DASHBOARD_PASSWORD%"=="CHANGE-ME-BEFORE-DEPLOY" (
  echo.
  echo  [FATAL] DASHBOARD_PASSWORD is still the placeholder.
  echo          Edit this file and set a real password, or set
  echo          DASHBOARD_IP_ALLOWLIST if you deliberately want IP-only access.
  echo.
  exit /b 1
)
if "%DASHBOARD_PASSWORD%"=="" (
  echo.
  echo  [FATAL] DASHBOARD_PASSWORD is empty - the console would be unprotected.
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

python -m uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
