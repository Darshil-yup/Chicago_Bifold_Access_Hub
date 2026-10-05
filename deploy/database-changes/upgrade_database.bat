@echo off
setlocal
title Chicago BiFold Hub - database upgrade
cd /d "%~dp0"

set PY=
where py >nul 2>&1 && set PY=py -3
if not defined PY where python >nul 2>&1 && set PY=python
if not defined PY (
  echo Python 3 was not found. Install Python 3 with pyodbc, or ask us for help.
  pause & exit /b 2
)

echo.
echo  Chicago BiFold Hub - database upgrade
echo  --------------------------------------
echo  Before you continue:
echo    * close Access on every PC and stop the Hub
echo    * a backup is made automatically before any change
echo.
set /p DB=Full path to DBMS_be.accdb (e.g. Z:\Database\DBMS_be.accdb): 
if not exist "%DB%" ( echo File not found: %DB% & pause & exit /b 2 )

echo.
echo  [1] Preview only - shows what would change, changes nothing
echo  [2] Apply the changes
set /p CH=Choose 1 or 2: 
echo.
if "%CH%"=="2" (
  %PY% upgrade_database.py --db "%DB%" --apply
) else (
  %PY% upgrade_database.py --db "%DB%"
)
echo.
echo  A report was saved in the "reports" folder next to this file.
pause
