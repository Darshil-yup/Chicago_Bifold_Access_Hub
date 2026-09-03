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
set DASHBOARD_PASSWORD=CHANGE-ME-BEFORE-DEPLOY

REM --- automatic sync -----------------------------------------------------
set AUTO_SYNC_ENABLED=1
set AUTO_SYNC_SECONDS=15

REM --- read mirror ------------------------------------------------------
set MIRROR_REFRESH_SECONDS=600
set PART_IMAGE_BASE_DIR=Z:\Database\Documnts\Part

REM --- logging ----------------------------------------------------------
set LOG_DIR=%~dp0..\access-hub\logs
set LOG_LEVEL=INFO

python -m uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
