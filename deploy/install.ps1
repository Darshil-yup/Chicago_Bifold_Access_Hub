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

function Get-LanIp {
    # The IPv4 of the adapter that actually has a default route (real LAN),
    # skipping VirtualBox/Hyper-V/Wi-Fi-Direct adapters that have no gateway.
    $g = Get-NetIPConfiguration -ErrorAction SilentlyContinue |
        Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' } |
        Select-Object -First 1 -ExpandProperty IPv4Address
    if ($g) { return $g.IPAddress }
    Get-NetIPAddress -AddressFamily IPv4 -PrefixOrigin Dhcp, Manual -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike '169.*' -and $_.IPAddress -ne '127.0.0.1' } |
        Select-Object -First 1 -ExpandProperty IPAddress
}

function Get-UncForMappedPath {
    <#
      A drive letter like Z:\ is a PER-USER mapping. A Windows service does not
      have the interactive user's mappings, so "Z:\Database\DBMS_be.accdb" is
      unreachable from the service even though it resolves fine in this console.
      Returns the equivalent \\server\share\... path, or $null if the letter is
      a local disk (or the mapping cannot be resolved).
    #>
    param([string]$Path)
    if ($Path -notmatch '^([A-Za-z]):(\\.*)?$') { return $null }
    $letter = $Matches[1].ToUpper()
    $rest = $Matches[2]
    $remote = $null
    # HKCU survives elevation for the same user; the other two can be blank in
    # an elevated console, so try all three.
    try {
        $remote = (Get-ItemProperty -Path "HKCU:\Network\$letter" -ErrorAction Stop).RemotePath
    } catch {
        try {
            $d = Get-PSDrive -Name $letter -ErrorAction Stop
            if ($d.DisplayRoot -like "\\*") { $remote = $d.DisplayRoot }
        } catch { }
        if (-not $remote) {
            $c = Get-CimInstance Win32_NetworkConnection -ErrorAction SilentlyContinue |
                 Where-Object { $_.LocalName -eq "${letter}:" } | Select-Object -First 1
            if ($c) { $remote = $c.RemoteName }
        }
    }
    if (-not $remote) { return $null }
    return ($remote.TrimEnd('\') + $rest)
}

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

# Registering a Windows service needs elevation. Fail fast with a clear message
# rather than half-installing and dying at the nssm step.
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
           ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host ""
    Write-Host "This installer registers a Windows service and must run as Administrator." -ForegroundColor Red
    Note "Close this window. Open PowerShell via Start -> right-click -> 'Run as administrator', then:"
    Note "    cd `"$repo`""
    Note "    powershell -ExecutionPolicy Bypass -File deploy\install.ps1"
    exit 1
}

# -- 2. venv + dependencies -------------------------------------------
Write-Host ""
Write-Host "Python environment"
if (-not (Test-Path $venvPy)) {
    & python -m venv $venv
    if (-not $?) { throw "venv creation failed" }
    Ok "created .venv"
} else { Ok ".venv exists" }
try { & $venvPy -m pip install --upgrade pip -q } catch { }   # nice-to-have, never fatal
$wheels = Join-Path $here "wheels"
if (Test-Path $wheels) {
    # Offline install from bundled wheels (client PC needs no internet).
    & $venvPy -m pip install --no-index --find-links "$wheels" -r $reqs
    if (-not $?) {
        Note "offline wheel install incomplete - retrying with internet"
        & $venvPy -m pip install -r $reqs
    }
} else {
    & $venvPy -m pip install -r $reqs
}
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

    # The QR on the dashboard encodes this. Port is always 8000; only the host
    # varies. Offer the detected LAN IP as the default - the operator just
    # presses Enter, or types a reserved hostname/IP instead.
    $lanIp = Get-LanIp
    if ($lanIp) {
        $suggested = "http://${lanIp}:8000"
        $appUrl = Read-Host "Public app URL for the onboarding QR [$suggested]"
        if (-not $appUrl) { $appUrl = $suggested }
    } else {
        $appUrl = Read-Host "Public app URL for the onboarding QR (e.g. http://192.168.1.50:8000)"
    }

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

# -- 4. validate paths, and make them service-reachable -------------------
#
# The single most common way this install fails on a client site: the Access
# database lives on a mapped drive (Z:\Database\DBMS_be.accdb), the paths test
# fine in this console, and then the service - running as LocalSystem, which has
# no drive mappings and no network identity - cannot open the file. /health
# never goes green and the cause is not obvious from the error.
#
# So: rewrite mapped-drive paths to their UNC equivalent, and if any path is a
# UNC, offer to run the service as an account that can actually reach the share.
function Get-LocalSetting {
    param([string]$Key)
    $m = Select-String -Path $localBat -Pattern ("^set " + [regex]::Escape($Key) + "=(.*)$")
    if ($m) { return $m.Matches.Groups[1].Value.Trim() } else { return "" }
}
function Get-RunBatDefault {
    # Some paths (PART_DOC_BASE_DIR) are only defined as defaults in
    # run-hub.bat, never prompted for. They still live on the share, so they
    # still need the mapped-drive -> UNC treatment.
    param([string]$Key)
    $m = Select-String -Path $runBat -Pattern ("^set " + [regex]::Escape($Key) + "=(.*)$")
    if ($m) { return $m.Matches.Groups[1].Value.Trim() } else { return "" }
}
function Set-LocalSetting {
    param([string]$Key, [string]$Value)
    $lines = Get-Content $localBat
    $pat = "^set " + [regex]::Escape($Key) + "="
    if ($lines -match $pat) {
        $lines = $lines | ForEach-Object { if ($_ -match $pat) { "set $Key=$Value" } else { $_ } }
    } else {
        $lines += "set $Key=$Value"
    }
    Set-Content -Path $localBat -Value $lines -Encoding ascii
}

$needsNetworkIdentity = $false
foreach ($key in @("ACCESS_DB_PATH", "PART_IMAGE_BASE_DIR", "PART_DOC_BASE_DIR")) {
    $val = Get-LocalSetting $key
    if (-not $val) { $val = Get-RunBatDefault $key }
    if (-not $val) { continue }
    $unc = Get-UncForMappedPath $val
    if ($unc) {
        Note "$key is on mapped drive $($val.Substring(0,2)) - a service cannot see that."
        if (Test-Path -LiteralPath $unc) {
            Set-LocalSetting $key $unc
            Ok "$key rewritten to UNC: $unc"
            $val = $unc
        } else {
            Write-Host "  [FATAL] could not reach the UNC form of $key : $unc" -ForegroundColor Red
            Note "Re-run with -Reconfigure and enter the \\server\share\... path directly."
            exit 1
        }
    }
    if ($val -like "\\*") { $needsNetworkIdentity = $true }
    if ($key -eq "ACCESS_DB_PATH") {
        if (-not (Test-Path -LiteralPath $val)) {
            Write-Host "  [FATAL] ACCESS_DB_PATH not reachable: $val" -ForegroundColor Red
            Note "Is the share online, and does this account have permission to it?"
            exit 1
        }
        Ok "ACCESS_DB_PATH reachable"
    }
}

# Service identity. LocalSystem is right for a local .accdb and wrong for a
# share: on the network it presents the machine account, which most file
# servers do not grant. Ask once; -Reconfigure asks again.
$svcUser = $null
$svcPass = $null
if ($needsNetworkIdentity) {
    Write-Host ""
    Write-Host "Service account" -ForegroundColor Yellow
    Note "The database is on a network share. The service must run as a user"
    Note "that has access to it - LocalSystem does not."
    $existing = (Get-CimInstance Win32_Service -Filter "Name='$ServiceName'" -ErrorAction SilentlyContinue).StartName
    if ($existing -and $existing -ne "LocalSystem" -and -not $Reconfigure) {
        Ok "service already runs as $existing (use -Reconfigure to change)"
    } else {
        Note "Enter a domain or local account with read/write on the share,"
        Note "e.g. CONTOSO\\hubservice. Leave blank to keep LocalSystem (only"
        Note "correct if the share grants access to this computer's account)."
        $svcUser = Read-Host "Service account"
        if ($svcUser) {
            $sec = Read-Host "Password for $svcUser" -AsSecureString
            $svcPass = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
                [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
            if (-not $svcPass) {
                Write-Host "  [FATAL] a password is required for $svcUser." -ForegroundColor Red
                exit 1
            }
        } else {
            Note "keeping LocalSystem - if /health does not go green, re-run with -Reconfigure"
        }
    }
}

# -- 5. service -------------------------------------------------
Write-Host ""
Write-Host "Windows service '$ServiceName'"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

# nssm writes to stderr on non-zero exit; under EAP=Stop that aborts the whole
# script. Run the nssm block tolerantly (stderr -> $null) and check exit codes.
$ErrorActionPreference = "Continue"

function Set-NssmParam {
    param([string]$Key, [string[]]$Values)
    & $nssm set $ServiceName $Key @Values 2>$null | Out-Null
}

$cmdExe = Join-Path $env:SystemRoot "System32\cmd.exe"
# 'cmd /c call "<bat>"' - the leading 'call' stops cmd from stripping the outer
# quotes, so a repo path containing spaces survives. Plain 'cmd /c "<bat>"'
# breaks: cmd runs D:\project\Inventory and stops at the space.
$cmdArgs = "/c call `"$runBat`""

$svcExists = [bool](Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)
if ($svcExists) {
    & $nssm stop $ServiceName confirm 2>$null | Out-Null
    Ok "stopped existing service for update"
} else {
    & $nssm install $ServiceName "$cmdExe" 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        $ErrorActionPreference = "Stop"
        throw "nssm install failed (exit $LASTEXITCODE). Run this in an elevated PowerShell."
    }
    Ok "installed service"
}
# Force these every run so an earlier broken install is repaired in place.
Set-NssmParam Application    @($cmdExe)
Set-NssmParam AppParameters  @($cmdArgs)
Set-NssmParam AppDirectory   @($repo)
Set-NssmParam DisplayName    @("Chicago Bifold - Access Hub")
Set-NssmParam Description     @("Queues worker transactions and syncs them into MS Access; serves the worker app.")
Set-NssmParam Start           @("SERVICE_AUTO_START")
Set-NssmParam AppStdout       @((Join-Path $logDir "service-out.log"))
Set-NssmParam AppStderr       @((Join-Path $logDir "service-err.log"))
Set-NssmParam AppRotateFiles  @("1")
Set-NssmParam AppRotateBytes  @("5000000")
Set-NssmParam AppExit         @("Default", "Restart")
Set-NssmParam AppRestartDelay @("5000")
if ($svcUser) {
    # nssm grants "Log on as a service" to the account as part of this.
    & $nssm set $ServiceName ObjectName $svcUser $svcPass 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Fail "could not set the service account to $svcUser (exit $LASTEXITCODE)."
        Note "Check the username format (DOMAIN\\user or .\\user) and the password."
        $ErrorActionPreference = "Stop"
        exit 1
    }
    Ok "service runs as $svcUser"
}
$svcPass = $null
Ok "service configured"

# -- 5b. firewall --------------------------------------------
# Windows blocks unsolicited inbound connections by default, so without this
# rule the Hub answers on localhost - which is all the health check below would
# ever see - while every phone on the LAN times out. Domain + Private only; the
# Hub has no business being reachable from a public network.
$fwName = "Chicago Bifold Access Hub (TCP 8000)"
$fwExisting = Get-NetFirewallRule -DisplayName $fwName -ErrorAction SilentlyContinue
if ($fwExisting) {
    Set-NetFirewallRule -DisplayName $fwName -Enabled True -Action Allow `
        -Profile Domain, Private -ErrorAction SilentlyContinue | Out-Null
    Ok "firewall rule present (TCP 8000 inbound, Domain+Private)"
} else {
    try {
        New-NetFirewallRule -DisplayName $fwName -Direction Inbound -Action Allow `
            -Protocol TCP -LocalPort 8000 -Profile Domain, Private `
            -Description "Worker devices reach the Access Hub PWA and API on this port." `
            -ErrorAction Stop | Out-Null
        Ok "opened TCP 8000 inbound (Domain+Private)"
    } catch {
        Fail "could not add the firewall rule for TCP 8000."
        Note "Phones will not reach the Hub until it exists. Add it by hand:"
        Note "  netsh advfirewall firewall add rule name=`"$fwName`" dir=in action=allow protocol=TCP localport=8000"
    }
}

# -- 6. start + verify ---------------------------------------
& $nssm start $ServiceName 2>$null | Out-Null
Start-Sleep -Milliseconds 500
$ErrorActionPreference = "Stop"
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
    $ip = Get-LanIp
    if (-not $ip) { $ip = "<this-PC-LAN-IP>" }
    Write-Host "Access Hub is up." -ForegroundColor Green
    Write-Host "  Worker app : http://${ip}:8000/"
    Write-Host "  Console    : http://${ip}:8000/dashboard"
    Write-Host "  Onboard devices: open the console and show the QR under 'Add a worker device'."
    # The loop above proved localhost. Phones use the LAN address, and that is
    # the path a firewall or an adapter on the wrong profile actually breaks.
    if ($ip -notlike "<*") {
        Write-Host ""
        try {
            $lanHealth = Invoke-RestMethod -Uri "http://${ip}:8000/health" -TimeoutSec 5
            if ($lanHealth.status -in @("ok", "attention")) { Ok "reachable over the LAN at $ip - phones can connect" }
        } catch {
            Fail "the Hub answers on localhost but NOT on $ip - phones will not connect."
            Note "Check the firewall rule '$fwName' and that this adapter's network"
            Note "profile is Private or Domain, not Public:  Get-NetConnectionProfile"
        }
    }
} else {
    Write-Host "Service started but /health did not report healthy in 30s." -ForegroundColor Yellow
    $svc = Get-CimInstance Win32_Service -Filter "Name='$ServiceName'" -ErrorAction SilentlyContinue
    if ($svc) { Note "service state: $($svc.State), running as $($svc.StartName)" }
    Write-Host "Check access-hub\logs\service-err.log and access-hub\logs\hub.log"
    Write-Host ""
    Write-Host "Most likely causes, in order:" -ForegroundColor Yellow
    if ($svc -and $svc.StartName -eq "LocalSystem" -and $needsNetworkIdentity) {
        Note "1. The database is on a share and the service runs as LocalSystem,"
        Note "   which has no access to it. Re-run with -Reconfigure and give a"
        Note "   domain account that can read the share."
    } else {
        Note "1. The account running the service cannot open ACCESS_DB_PATH."
    }
    Note "2. The 64-bit Access Database Engine is missing (re-run with -CheckOnly)."
    Note "3. Port 8000 is already in use:  netstat -ano | findstr :8000"
    exit 1
}
