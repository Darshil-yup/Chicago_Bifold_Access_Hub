<#
    Snapshot the Hub's local state (queue DB, mirror DB, logs) to a dated folder
    and prune snapshots older than -KeepDays.

    The Access database itself is NOT backed up here - that lives on the company
    file server and is the responsibility of whatever backs that server up.

    Schedule daily via Task Scheduler:
      schtasks /create /tn "AccessHubBackup" /tr "powershell -File C:\path\deploy\backup.ps1" /sc daily /st 02:00
#>
param(
    [string]$Dest = "D:\HubBackups",
    [int]$KeepDays = 30
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$src  = Join-Path (Split-Path -Parent $here) "access-hub"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$out  = Join-Path $Dest $stamp
New-Item -ItemType Directory -Force -Path $out | Out-Null

foreach ($f in @("pending_transactions.db", "mirror.db")) {
    $p = Join-Path $src $f
    if (Test-Path $p) { Copy-Item $p $out }
}
$logs = Join-Path $src "logs"
if (Test-Path $logs) { Copy-Item $logs (Join-Path $out "logs") -Recurse }

Get-ChildItem $Dest -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.CreationTime -lt (Get-Date).AddDays(-$KeepDays) } |
    Remove-Item -Recurse -Force

Write-Host "Backup written to $out"
