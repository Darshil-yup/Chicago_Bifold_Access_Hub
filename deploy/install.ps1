#Requires -Version 5.1
<#
    Access Hub - one-command first-time setup for a client Windows PC.

    Idempotent: safe to re-run to update dependencies or restart the service.

        .\deploy\install.ps1              full install / update
        .\deploy\install.ps1 -CheckOnly   preflight only, change nothing
        .\deploy\install.ps1 -Reconfigure re-prompt for config even if it exists

    Prerequisites it CHECKS (never installs): 64-bit Python 3.10+, the 64-bit
    Microsoft Access Database Engine, and NSSM. Missing ones are reported with
    download links.
#>
param(
    [switch]$CheckOnly,
    [switch]$Reconfigure,
    [string]$ServiceName = "ChicagoAccessHub"
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
$venv = Join-Path $repo ".venv"
$venvPy = Join-Path $venv "Scripts\python.exe"
$reqs = Join-Path $repo "access-hub\requirements.txt"
$localBat = Join-Path $here "hub.local.bat"
$runBat = Join-Path $here "run-hub.bat"
$logDir = Join-Path $repo "access-hub\logs"

function Fail($msg) { Write-Host "  [FAIL] $msg" -ForegroundColor Red }
function Ok($msg)   { Write-Host "  [ ok ] $msg" -ForegroundColor Green }
function Note($msg) { Write-Host "         $msg" -ForegroundColor DarkGray }

# -- 1. preflight --------------------------------------------------------
Write-Host "Preflight checks"
$problems = 0

# Python: on PATH, >= 3.10, 64-bit
$py = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $py) {
    Fail "Python not on PATH."
    Note "Install 64-bit Python 3.10+ from https://www.python.org/downloads/windows/"
    Note "Tick 'Add python.exe to PATH' in the installer."
    $problems++
} else {
    $info = & python -c "import struct,sys;print(struct.calcsize('P')*8);print('%d.%d'%sys.version_info[:2])"
    $bits = [int]$info[0]; $ver = [version]$info[1]
    if ($bits -ne 64) { Fail "Python is $bits-bit; the Access engine needs 64-bit Python."; $problems++ }
    elseif ($ver -lt [version]"3.10") { Fail "Python $ver is too old; need 3.10+."; $problems++ }
    else { Ok "Python $ver (64-bit)" }
}

# Access Database Engine, via pyodbc drivers. Use the venv python if present,
# else system python; if neither pyodbc is importable, report the engine.
$driverProbe = @'
import sys
try:
    import pyodbc
except Exception:
    print("NO_PYODBC"); sys.exit(0)
print("HAVE" if any("Microsoft Access Driver" in d for d in pyodbc.drivers()) else "NO_DRIVER")
'@
$probePy = if (Test-Path $venvPy) { $venvPy } elseif ($py) { "python" } else { $null }
if ($probePy) {
    $res = ($driverProbe | & $probePy -)
    switch -Wildcard ($res) {
        "*HAVE*"      { Ok "Access Database Engine (Microsoft Access Driver present)" }
        "*NO_DRIVER*" {
            Fail "Microsoft Access Database Engine not found (64-bit)."
            Note "Download 'Access Database Engine 2016 Redistributable' (x64) from"
            Note "https://www.microsoft.com/en-us/download/details.aspx?id=54920"
            Note "If 32-bit Office is installed, run:  AccessDatabaseEngine_X64.exe /quiet"
            $problems++
        }
        default {
            Note "pyodbc not importable yet; it installs with dependencies - re-run to confirm the driver."
        }
    }
}

# NSSM
$nssm = Join-Path $here "vendor\nssm.exe"
if (-not (Test-Path $nssm)) {
    $onPath = (Get-Command nssm -ErrorAction SilentlyContinue)
    if ($onPath) { $nssm = $onPath.Source; Ok "NSSM ($nssm)" }
    else {
        Fail "NSSM not found."
        Note "See deploy/vendor/README.md - download win64/nssm.exe from https://nssm.cc/download"
        Note "and place it at deploy/vendor/nssm.exe (or put 'nssm' on PATH)."
        $problems++
    }
} else { Ok "NSSM (deploy/vendor/nssm.exe)" }

if ($problems -gt 0) {
    Write-Host ""
    Write-Host "$problems prerequisite(s) missing. Fix the above and re-run." -ForegroundColor Red
    exit 1
}
Write-Host "All prerequisites present." -ForegroundColor Green
if ($CheckOnly) { exit 0 }

# -- 2. venv + dependencies -------------------------------------------
Write-Host ""
Write-Host "Python environment"
if (-not (Test-Path $venvPy)) {
    & python -m venv $venv
    if (-not $?) { throw "venv creation failed" }
    Ok "created .venv"
} else { Ok ".venv exists" }
& $venvPy -m pip install --upgrade pip | Out-Null
& $venvPy -m pip install -r $reqs
if (-not $?) { throw "pip install failed" }
Ok "dependencies installed"

# -- 3. config ------------------------------------------------------
Write-Host ""
Write-Host "Configuration"
if ((Test-Path $localBat) -and -not $Reconfigure) {
    Ok "deploy/hub.local.bat exists (use -Reconfigure to redo)"
} else {
    $pw = Read-Host "Dashboard password (protects the ops console)" -AsSecureString
    $pwPlain = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
        [Runtime.InteropServices.Marshal]::SecureStringToBSTR($pw))
    $accdb = Read-Host "Full path to the Access .accdb (e.g. Z:\Database\DBMS_be.accdb)"
    $imgs = Read-Host "Part-image folder (blank = Z:\Database\Part Images)"
    if (-not $imgs) { $imgs = "Z:\Database\Part Images" }
    $appUrl = Read-Host "Public app URL for the onboarding QR (blank = auto-detect from Host)"

    $lines = @(
        "@echo off",
        "REM  Machine-local secrets and overrides. NOT tracked in git.",
        "set DASHBOARD_PASSWORD=$pwPlain",
        "set ACCESS_DB_PATH=$accdb",
        "set PART_IMAGE_BASE_DIR=$imgs"
    )
    if ($appUrl) { $lines += "set PUBLIC_APP_URL=$appUrl" }
    Set-Content -Path $localBat -Value $lines -Encoding ascii
    Ok "wrote deploy/hub.local.bat"
}

# -- 4. validate paths --------------------------------------------
$accMatch = Select-String -Path $localBat -Pattern '^set ACCESS_DB_PATH=(.+)$'
$accPath = if ($accMatch) { $accMatch.Matches.Groups[1].Value.Trim() } else { "" }
if ($accPath -and -not (Test-Path $accPath)) {
    Write-Host "  [FATAL] ACCESS_DB_PATH not reachable: $accPath" -ForegroundColor Red
    Note "Is the share mounted for the account that will run the service?"
    exit 1
}
Ok "ACCESS_DB_PATH reachable"

# -- 5. service -------------------------------------------------
Write-Host ""
Write-Host "Windows service '$ServiceName'"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
& $nssm status $ServiceName 2>$null | Out-Null
if ($LASTEXITCODE -eq 0) {
    & $nssm stop $ServiceName confirm | Out-Null
    Ok "stopped existing service for update"
} else {
    & $nssm install $ServiceName "cmd.exe" "/c `"$runBat`""
    Ok "installed service"
}
& $nssm set $ServiceName AppDirectory   $repo            | Out-Null
& $nssm set $ServiceName DisplayName    "Chicago Bifold - Access Hub" | Out-Null
& $nssm set $ServiceName Description     "Queues worker transactions and syncs them into MS Access; serves the worker app." | Out-Null
& $nssm set $ServiceName Start          SERVICE_AUTO_START | Out-Null
& $nssm set $ServiceName AppStdout      (Join-Path $logDir "service-out.log") | Out-Null
& $nssm set $ServiceName AppStderr      (Join-Path $logDir "service-err.log") | Out-Null
& $nssm set $ServiceName AppRotateFiles 1 | Out-Null
& $nssm set $ServiceName AppRotateBytes 5000000 | Out-Null
& $nssm set $ServiceName AppExit Default Restart | Out-Null
& $nssm set $ServiceName AppRestartDelay 5000 | Out-Null

# -- 6. start + verify ---------------------------------------
& $nssm start $ServiceName | Out-Null
Write-Host "  waiting for /health ..."
$ok = $false
foreach ($i in 1..30) {
    Start-Sleep -Seconds 1
    try {
        $h = Invoke-RestMethod -Uri "http://localhost:8000/health" -TimeoutSec 2
        if ($h.status -in @("ok", "attention")) { $ok = $true; break }
    } catch { }
}
Write-Host ""
if ($ok) {
    $ip = (Get-NetIPAddress -AddressFamily IPv4 -PrefixOrigin Dhcp, Manual -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike "169.*" -and $_.IPAddress -ne "127.0.0.1" } |
        Select-Object -First 1 -ExpandProperty IPAddress)
    if (-not $ip) { $ip = "<this-PC-LAN-IP>" }
    Write-Host "Access Hub is up." -ForegroundColor Green
    Write-Host "  Worker app : http://${ip}:8000/"
    Write-Host "  Console    : http://${ip}:8000/dashboard"
    Write-Host "  Onboard devices: open the console and show the QR under 'Add a worker device'."
} else {
    Write-Host "Service started but /health did not report healthy in 30s." -ForegroundColor Yellow
    Write-Host "Check access-hub\logs\service-err.log and access-hub\logs\hub.log"
    exit 1
}
