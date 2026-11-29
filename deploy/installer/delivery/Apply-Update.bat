@echo off
setlocal EnableDelayedExpansion

:: ------------------------------------------------------------------
:: Work from a LOCAL copy. The administrator window Windows opens next does not get mapped network
:: drives (Z: ...) and cannot read from them ("No such file or directory"), so the package and this
:: file are copied to a local folder first and the update runs from there.
:: ------------------------------------------------------------------
set "STAGE=%PUBLIC%\AccessHubUpdate"
if /i not "%~dp0"=="%STAGE%\" (
    echo Copying the update to this PC first ^(%STAGE%^)...
    rmdir /s /q "%STAGE%" >nul 2>&1
    mkdir "%STAGE%" >nul 2>&1
    copy /y "%~dp0*.hubpkg" "%STAGE%\" >nul
    if errorlevel 1 (
        echo [ERROR] Could not copy the update package to "%STAGE%".
        echo Copy this whole folder to the C: drive of the PC that runs the Hub and start Apply-Update.bat from there.
        pause
        exit /b 1
    )
    copy /y "%~f0" "%STAGE%\Apply-Update.bat" >nul
    start "" "%STAGE%\Apply-Update.bat"
    exit /b
)
cd /d "%~dp0"

:: ------------------------------------------------------------------
:: Chicago BiFold Access Hub - apply an update (.hubpkg)
::  * asks for administrator rights ONCE (the first window closes itself)
::  * refuses to run twice at the same time
::  * always makes sure the Hub service is running again at the end
:: ------------------------------------------------------------------

net session >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo Asking for administrator rights. A new window will open; this one closes.
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

echo ========================================================
echo    Chicago BiFold Access Hub - Module Update
echo ========================================================
echo.

:: Only one update at a time: two at once fight over the same files and leave the service stopped.
tasklist /fi "imagename eq hub-update.exe" 2>nul | find /i "hub-update.exe" >nul
if %ERRORLEVEL% equ 0 (
    echo [WAIT] An update is already running on this PC.
    echo Please wait for it to finish ^(about 1 minute^), then run this again only if needed.
    echo Do not close it while it works.
    pause
    exit /b 1
)

set "PKG="
for %%F in ("%~dp0*.hubpkg") do set "PKG=%%F"
if "%PKG%"=="" (
    echo [ERROR] Could not find any .hubpkg update file in this folder.
    echo Please keep Apply-Update.bat and the .hubpkg file together.
    pause
    exit /b 1
)

set "UPDATER="
set "INSTALL_ROOT="
set "DATA_ROOT="
for %%R in ("%ProgramFiles%\Chicago BiFold Access Hub" "C:\Program Files\Chicago BiFold Access Hub" "%ProgramFiles%\Chicago BiFold Hub" "C:\Program Files\Chicago BiFold Hub") do (
    if not defined UPDATER if exist "%%~R\hub-update.exe" (
        set "UPDATER=%%~R\hub-update.exe"
        set "INSTALL_ROOT=%%~R"
    )
)
if defined INSTALL_ROOT (
    echo !INSTALL_ROOT! | find /i "Access Hub" >nul
    if !ERRORLEVEL! equ 0 (set "DATA_ROOT=%ProgramData%\Chicago BiFold Access Hub") else (set "DATA_ROOT=%ProgramData%\Chicago BiFold Hub")
)

:: Not in a standard folder: find it from the Windows registry
if not defined UPDATER (
    for /f "tokens=2*" %%A in ('reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{A0BC9D1E-6F84-4A0F-9F79-6D3B3C7F1F4C}_is1" /v InstallLocation 2^>nul') do (
        if exist "%%B\hub-update.exe" (
            set "UPDATER=%%B\hub-update.exe"
            set "INSTALL_ROOT=%%B"
            set "DATA_ROOT=%ProgramData%\Chicago BiFold Access Hub"
        )
    )
)

if not defined UPDATER (
    echo [ERROR] Could not find Chicago BiFold Access Hub installation on this PC.
    echo Please verify that the software was previously installed.
    pause
    exit /b 1
)

set "SVC=ChicagoAccessHub"
set "LOG=%DATA_ROOT%\updates\history.log"

echo Applying update package: %PKG%
echo Target directory: %INSTALL_ROOT%
echo Data directory:   %DATA_ROOT%
echo.
echo The Hub stops for about a minute while it updates. Please do not close this window.
echo.

"%UPDATER%" "%PKG%" --install-root "%INSTALL_ROOT%" --data-root "%DATA_ROOT%"
set "RC=%ERRORLEVEL%"

echo.
if "%RC%"=="0" (
    echo [SUCCESS] Update applied.
) else (
    echo [NOTE] The updater finished with code %RC%. It tries to put the previous version back.
)

:: Whatever happened, the Hub must be running again.
echo.
echo Checking that the Hub service is running...
sc query %SVC% 2>nul | find "RUNNING" >nul
if %ERRORLEVEL% neq 0 (
    echo The service is not running. Starting it...
    "%INSTALL_ROOT%\nssm.exe" start %SVC% >nul 2>&1
    sc start %SVC% >nul 2>&1
)

set "UP=0"
for /l %%I in (1,1,90) do (
    if "!UP!"=="0" (
        powershell -NoProfile -Command "try { if ((Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 http://localhost:8000/health).StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
        if !ERRORLEVEL! equ 0 (set "UP=1") else (timeout /t 2 /nobreak >nul)
    )
)

if "!UP!"=="1" (
    echo [OK] The Hub is running and healthy.
) else (
    echo [PROBLEM] The Hub did not come up within 3 minutes.
    echo Please send us a photo of this window and the file:
    echo   %LOG%
    echo Last lines of that file:
    if exist "%LOG%" powershell -NoProfile -Command "Get-Content -LiteralPath '%LOG%' -Tail 5"
)

echo.
pause
