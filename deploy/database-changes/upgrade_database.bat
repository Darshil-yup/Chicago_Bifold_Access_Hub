@echo off
setlocal enabledelayedexpansion
title Chicago BiFold Hub - database upgrade
cd /d "%~dp0"

rem Find a Python 3 that can run the tool. PATH alone is not reliable: this window is often elevated
rem ("Administrator"), a per-user install is not on the administrator's PATH, the Microsoft Store
rem "python" stub answers but runs nothing, and the py launcher can point at an uninstalled version.
rem So: PATH first, then the py launcher, then the standard install folders of every user.
set PY=
set RUNNABLE=
set TRIED=

call :try python
call :try py -3
call :try py -3.13
call :try py -3.12
call :try py -3.11
call :try py -3.10
call :try py -3.9
if not defined PY for /d %%U in ("C:\Users\*") do for /d %%D in ("%%U\AppData\Local\Programs\Python\Python3*") do call :try "%%D\python.exe"
if not defined PY for /d %%D in ("%ProgramFiles%\Python3*") do call :try "%%D\python.exe"
if not defined PY call :scan_x86
if not defined PY for /d %%D in ("C:\Python3*") do call :try "%%D\python.exe"

if not defined PY if defined RUNNABLE (
  echo.
  echo  Python was found: !RUNNABLE!
  echo  but it does not have the pyodbc package, which the tool needs.
  set /p ANS=Install pyodbc now? It needs internet. Y or N:
  if /i "!ANS!"=="Y" (
    !RUNNABLE! -m pip install pyodbc
    !RUNNABLE! -c "import pyodbc" >nul 2>&1 && set "PY=!RUNNABLE!"
  )
)

if not defined PY (
  echo.
  if defined RUNNABLE (
    echo  pyodbc is still missing. Run this, then start this file again:
    echo      !RUNNABLE! -m pip install pyodbc
  ) else (
    echo  Python 3 was not found on this PC.
    echo.
    echo  Running as user : %USERNAME%
    echo  Looked here     : !TRIED!
    echo.
    echo  If Python IS installed, the likely cause is that it was installed for a different Windows user
    echo  than the one running this window ^(it says Administrator^). Do one of these:
    echo    1. Right-click this file and choose Open, not Run as administrator, as the user who installed Python.
    echo    2. Or reinstall Python and choose Install for all users, tick Add python.exe to PATH.
    echo    3. Or run in a new window:  where python    and tell us what it prints.
    echo  Then run once:  python -m pip install pyodbc
  )
  echo  ^(Or use Upgrade-Database.exe if it came with your delivery - it needs no Python.^)
  echo.
  pause & exit /b 2
)

echo.
echo  Chicago BiFold Hub - database upgrade
echo  --------------------------------------
echo  Using: %PY%
echo.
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
exit /b 0

:scan_x86
for /d %%D in ("%ProgramFiles(x86)%\Python3*") do call :try "%%D\python.exe"
goto :eof

:try
rem %* is the whole command, e.g.  python   or   py -3   or   "C:\path with spaces\python.exe"
if defined PY goto :eof
%* -c "import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)" >nul 2>&1
if errorlevel 1 (
  set "TRIED=!TRIED! %*;"
  goto :eof
)
if not defined RUNNABLE set "RUNNABLE=%*"
%* -c "import pyodbc" >nul 2>&1 && set "PY=%*"
goto :eof
