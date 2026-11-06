@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

:: ------------------------------------------------------------------
:: Chicago BiFold Access Hub - set the two keys of the customer answer page.
::
:: Without them the Hub signs the links in a quote follow-up e-mail with a different key than the hosted answer page
:: checks, and a customer who confirms an answer sees "This link is not valid". With them the links work and the Hub
:: collects the answers.
::
:: It asks for the two values (FOLLOWUP_SECRET and FOLLOWUP_PULL_KEY: the same two the answer page has), writes them to
:: hub.env (the old file is kept as hub.env.bak), and restarts the Hub service.
:: ------------------------------------------------------------------

if not "%HUB_KEYS_TEST%"=="1" (
    net session >nul 2>&1
    if !ERRORLEVEL! neq 0 (
        echo Asking for administrator rights. A new window will open; this one closes.
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
        exit /b
    )
)

echo ========================================================
echo    Chicago BiFold Access Hub - customer answer page keys
echo ========================================================
echo.

set "ENVF=%ProgramData%\Chicago BiFold Access Hub\hub.env"
if not exist "%ENVF%" set "ENVF=%ProgramData%\Chicago BiFold Hub\hub.env"
if not exist "%ENVF%" (
    echo [ERROR] hub.env was not found under %ProgramData%. Is the Access Hub installed on this PC?
    pause
    exit /b 1
)
echo Settings file: %ENVF%
echo.
echo Paste each value (right-click pastes in this window) and press Enter.
echo.
set "SECRET="
set "PULL="
set /p "SECRET=FOLLOWUP_SECRET : "
set /p "PULL=FOLLOWUP_PULL_KEY : "

:: Values are trimmed of quotes and spaces; both must be there and look like a real key (at least 32 characters).
set "SECRET=!SECRET:"=!"
set "PULL=!PULL:"=!"
for /f "tokens=* delims= " %%A in ("!SECRET!") do set "SECRET=%%A"
for /f "tokens=* delims= " %%A in ("!PULL!") do set "PULL=%%A"
if "!SECRET!"=="" goto :bad
if "!PULL!"=="" goto :bad
if "!SECRET:~31,1!"=="" goto :bad
if "!PULL:~31,1!"=="" goto :bad
if not "!SECRET: =!"=="!SECRET!" goto :bad
if not "!PULL: =!"=="!PULL!" goto :bad

copy /y "%ENVF%" "%ENVF%.bak" >nul
set "TMPF=%ENVF%.new"
findstr /v /b /i /c:"FOLLOWUP_SECRET" /c:"FOLLOWUP_PULL_KEY" "%ENVF%" > "%TMPF%"
>> "%TMPF%" echo FOLLOWUP_SECRET=!SECRET!
>> "%TMPF%" echo FOLLOWUP_PULL_KEY=!PULL!
move /y "%TMPF%" "%ENVF%" >nul
if errorlevel 1 (
    echo [ERROR] Could not write %ENVF%.
    pause
    exit /b 1
)
echo.
echo [OK] The two keys are saved. The old file is kept as hub.env.bak.

if "%HUB_KEYS_TEST%"=="1" exit /b 0
echo.
echo Restarting the Hub service ^(about a minute^)...
net stop ChicagoAccessHub >nul 2>&1
net start ChicagoAccessHub >nul 2>&1
set "UP=0"
for /l %%I in (1,1,60) do (
    if "!UP!"=="0" (
        powershell -NoProfile -Command "try { if ((Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 http://localhost:8000/health).StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
        if !ERRORLEVEL! equ 0 (set "UP=1") else (timeout /t 2 /nobreak >nul)
    )
)
if "!UP!"=="1" (echo [OK] The Hub is running again.) else (echo [PROBLEM] The Hub did not come up. Start it from Services ^(ChicagoAccessHub^).)
echo.
echo On the dashboard, "Customer follow-up page address" should now say the hosted page link is OK.
pause
exit /b 0

:bad
echo.
echo [ERROR] Both values are needed, without spaces, and each is at least 32 characters. Nothing was changed.
pause
exit /b 1
