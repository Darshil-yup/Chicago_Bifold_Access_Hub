<#
.SYNOPSIS
    Checks that this PC can use the Access Hub and (optionally) the shared database.
    Run it on the Hub PC, or on any office / warehouse PC. It changes nothing.

.PARAMETER HubUrl
    The Hub's address, e.g. http://192.168.1.50:8000  (default: http://localhost:8000)

.PARAMETER DatabasePath
    Optional. The shared database as THIS PC sees it, e.g. \\HUBPC\Database\DBMS_be.accdb.
    Only needed on PCs that open the database in Access directly (the office front-end).
    Warehouse PCs that only use the web app do not need it.

.EXAMPLE
    .\network-check.ps1 -HubUrl http://192.168.1.50:8000
    .\network-check.ps1 -HubUrl http://192.168.1.50:8000 -DatabasePath \\HUBPC\Database\DBMS_be.accdb
#>
param(
    [string]$HubUrl = "http://localhost:8000",
    [string]$DatabasePath = ""
)

$ErrorActionPreference = "Continue"
$script:fails = 0
$script:warns = 0
function Ok($m)   { Write-Host "  [ ok ] $m" -ForegroundColor Green }
function Warn($m) { Write-Host "  [WARN] $m" -ForegroundColor Yellow; $script:warns++ }
function Fail($m) { Write-Host "  [FAIL] $m" -ForegroundColor Red;    $script:fails++ }
function Note($m) { Write-Host "         $m" -ForegroundColor DarkGray }

$HubUrl = $HubUrl.TrimEnd("/")
$uri = [Uri]$HubUrl
Write-Host ""
Write-Host "Access Hub network check  ($env:COMPUTERNAME -> $HubUrl)" -ForegroundColor Cyan

# -- 1. can this PC reach the Hub at all -----------------------------------
Write-Host "`nHub reachability"
$port = if ($uri.Port -gt 0) { $uri.Port } else { 8000 }
$t = Test-NetConnection -ComputerName $uri.Host -Port $port -WarningAction SilentlyContinue
if ($t.TcpTestSucceeded) {
    Ok "TCP $($uri.Host):$port is open"
} else {
    Fail "cannot connect to $($uri.Host):$port"
    Note "On the Hub PC: is the 'ChicagoAccessHub' service running? Is the firewall rule for TCP 8000 present?"
    Note "Is the Hub PC's network profile Private/Domain (not Public)?  Get-NetConnectionProfile"
    Note "Is the Hub PC awake and on the same network as this PC?"
}

# -- 2. /health ------------------------------------------------------------
$h = $null
if ($t.TcpTestSucceeded) {
    Write-Host "`nHub health"
    try {
        $h = Invoke-RestMethod -Uri "$HubUrl/health" -TimeoutSec 8
        switch ($h.status) {
            "ok"        { Ok "status: ok" }
            "attention" { Warn "status: attention - $($h.queue.needs_review) transaction(s) need review on the dashboard" }
            default     { Fail "status: $($h.status)" }
        }
        $a = $h.access
        if ($a.reachable) { Ok "database file reachable by the Hub" } else { Fail "the Hub cannot see the database file" }
        if ($a.reachable) {
            if ($a.can_open) { Ok "the Hub can open the database" } else { Fail "the Hub can see the file but cannot open it: $($a.error)" }
            if ($a.folder_writable -eq $false) { Fail "the Hub cannot create files in the database folder (Access needs Modify rights on the FOLDER): $($a.error)" }
            if ($a.path_kind -eq "mapped_drive") { Warn "the Hub uses a mapped drive letter; a service cannot see those. Use the \\server\share path." }
        }
        if ($a.locked) { Note "the database is currently open in Access by someone (normal; shared use is fine)" }
        if ($h.queue.pending -gt 25) { Warn "$($h.queue.pending) transactions waiting to reach Access" } else { Ok "queue: $($h.queue.pending) pending" }
        if ($h.auto_sync -and -not $h.auto_sync.enabled) { Warn "auto-sync is OFF - warehouse transactions will not reach Access until someone presses Sync now" }
        if ($h.auto_sync -and $h.auto_sync.enabled -and -not $h.auto_sync.worker_alive) { Fail "auto-sync is on but its worker is not running" }
    } catch {
        Fail "the Hub did not answer /health: $($_.Exception.Message)"
    }

    Write-Host "`nWeb pages a worker PC uses"
    foreach ($p in @("/", "/timesheet", "/timesheet/clock")) {
        try {
            $r = Invoke-WebRequest -Uri "$HubUrl$p" -UseBasicParsing -TimeoutSec 8
            if ($r.StatusCode -eq 200) { Ok "$p loads" } else { Warn "$p returned $($r.StatusCode)" }
        } catch { Fail "$p failed: $($_.Exception.Message)" }
    }
}

# -- 3. the shared database, as THIS PC sees it ----------------------------
if ($DatabasePath) {
    Write-Host "`nShared database from this PC"
    if ($DatabasePath -match '^[A-Za-z]:' -and (Get-PSDrive -Name $DatabasePath.Substring(0,1) -ErrorAction SilentlyContinue).DisplayRoot) {
        Note "$($DatabasePath.Substring(0,2)) is a mapped drive to $((Get-PSDrive -Name $DatabasePath.Substring(0,1)).DisplayRoot). Access links should use that UNC path so they survive a remap."
    }
    if (Test-Path -LiteralPath $DatabasePath) {
        Ok "database file visible"
        $folder = Split-Path -Parent $DatabasePath
        $probe = Join-Path $folder ("~netcheck-" + [Guid]::NewGuid().ToString("N").Substring(0,8) + ".tmp")
        try {
            Set-Content -LiteralPath $probe -Value "x" -ErrorAction Stop
            Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
            Ok "this user can create and delete files in the database folder (needed for Access's lock file)"
        } catch {
            Fail "this user CANNOT write to the database folder. Access needs Modify rights on the folder, not just the file."
        }
        try {
            $fs = [System.IO.File]::Open($DatabasePath, 'Open', 'ReadWrite', 'ReadWrite')
            $fs.Close(); Ok "file can be opened for read/write (shared)"
        } catch {
            Warn "file cannot be opened for read/write right now: $($_.Exception.Message)"
            Note "Either this user has read-only rights, or someone has the database open EXCLUSIVELY."
        }
        $lock = [IO.Path]::ChangeExtension($DatabasePath, ".laccdb")
        if ((Test-Path -LiteralPath $lock) -and ((Get-Item -LiteralPath $lock).Length -gt 0)) {
            Note "database currently open by about $([math]::Max(1,[int]((Get-Item -LiteralPath $lock).Length / 64))) user(s)"
        }
    } else {
        Fail "cannot see $DatabasePath from this PC (is the share online and does this user have access?)"
    }
}

# -- 4. only meaningful on the Hub PC itself -------------------------------
$svc = Get-CimInstance Win32_Service -Filter "Name='ChicagoAccessHub'" -ErrorAction SilentlyContinue
if ($svc) {
    Write-Host "`nThis is the Hub PC"
    if ($svc.State -eq "Running") { Ok "service running as $($svc.StartName)" } else { Fail "service state: $($svc.State)" }
    if ($svc.StartMode -ne "Auto") { Warn "service start mode is $($svc.StartMode); it should be Auto so it returns after a reboot" }
    $cfgDb = $null
    if ($h -and $h.access.path_kind -eq "unc" -and $svc.StartName -eq "LocalSystem") {
        Warn "the database is on a network path but the service runs as LocalSystem; if /health is not green, give the service a domain/share account"
    }
    $profiles = Get-NetConnectionProfile -ErrorAction SilentlyContinue
    if ($profiles | Where-Object { $_.NetworkCategory -eq "Public" }) {
        Warn "a network adapter is on the Public profile - the Hub's firewall rule only covers Private/Domain. Get-NetConnectionProfile"
    }
    $q = powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE 2>$null
    $ac = ($q | Select-String "Current AC Power Setting Index:\s*0x([0-9a-f]+)" | Select-Object -First 1)
    if ($ac) {
        $secs = [Convert]::ToInt32($ac.Matches[0].Groups[1].Value, 16)
        if ($secs -gt 0) { Warn "this PC goes to sleep after $([int]($secs/60)) minutes on mains power - every other PC loses the Hub then. Set sleep to Never." }
        else { Ok "sleep is disabled on mains power" }
    }
}

Write-Host ""
if ($script:fails -gt 0) {
    Write-Host "RESULT: $script:fails problem(s), $script:warns warning(s)." -ForegroundColor Red
    exit 1
}
Write-Host ("RESULT: OK" + $(if ($script:warns) { " ($script:warns warning(s))" } else { "" })) -ForegroundColor Green
exit 0
