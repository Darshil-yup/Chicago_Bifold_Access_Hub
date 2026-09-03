<#
    Install the Access Hub as an auto-start Windows service using NSSM.

    Prereq: NSSM  ->  https://nssm.cc/download  (put nssm.exe on PATH, or pass -Nssm)
    Run this script in an ELEVATED PowerShell (Run as Administrator).

    Uninstall:  nssm remove ChicagoAccessHub confirm
#>
param(
    [string]$Nssm = "nssm",
    [string]$ServiceName = "ChicagoAccessHub"
)

$ErrorActionPreference = "Stop"
$here     = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo     = Split-Path -Parent $here
$bat      = Join-Path $here "run-hub.bat"
$logDir   = Join-Path $repo "access-hub\logs"

if (-not (Test-Path $bat)) { throw "run-hub.bat not found next to this script." }
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

& $Nssm install $ServiceName "cmd.exe" "/c `"$bat`""
& $Nssm set $ServiceName AppDirectory $repo
& $Nssm set $ServiceName DisplayName  "Chicago Bifold - Access Hub"
& $Nssm set $ServiceName Description   "Queues worker transactions and syncs them into the MS Access database."
& $Nssm set $ServiceName Start         SERVICE_AUTO_START
& $Nssm set $ServiceName AppStdout     (Join-Path $logDir "service-out.log")
& $Nssm set $ServiceName AppStderr     (Join-Path $logDir "service-err.log")
& $Nssm set $ServiceName AppRotateFiles 1
& $Nssm set $ServiceName AppRotateBytes 5000000
# Restart automatically if the process exits
& $Nssm set $ServiceName AppExit Default Restart
& $Nssm set $ServiceName AppRestartDelay 5000

Write-Host ""
Write-Host "Installed service '$ServiceName'."
Write-Host "Edit deploy\run-hub.bat (set DASHBOARD_PASSWORD and paths), then:"
Write-Host "    $Nssm start $ServiceName"
Write-Host "    Get-Service $ServiceName"
