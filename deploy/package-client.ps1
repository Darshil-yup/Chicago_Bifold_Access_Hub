#Requires -Version 5.1
<#
    Build the client hand-off ZIP for the Access Hub.

    Produces a staged folder + .zip holding exactly what a client's Hub PC
    needs to run deploy\install.ps1:

        <name>/
          README-INSTALL.md
          docs/RUNBOOK.md
          access-hub/      (source only - no DBs, logs, caches, tests, .env)
          deploy/          (installer, launcher, backup, vendor\nssm.exe, webroot)

    Deliberately excluded: .venv, live SQLite DBs, logs, image_cache, .env,
    deploy\hub.local.bat (real secrets), __pycache__, _archive, the test suite,
    inventory/ (frontend + legacy Render backend source), internal planning docs.

        .\deploy\package-client.ps1
        .\deploy\package-client.ps1 -OutDir D:\handoff -Name AccessHub-v1.0
#>
param(
    [string]$OutDir,
    [string]$Name
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
if (-not $OutDir) { $OutDir = Join-Path $repo "dist" }
if (-not $Name)   { $Name   = "ChicagoAccessHub-" + (Get-Date -Format "yyyyMMdd") }

function Ok($m)   { Write-Host "  [ ok ] $m" -ForegroundColor Green }
function Note($m) { Write-Host "         $m" -ForegroundColor DarkGray }
function Fail($m) { Write-Host "  [FAIL] $m" -ForegroundColor Red }

$stage = Join-Path $OutDir $Name
$zip   = Join-Path $OutDir ($Name + ".zip")
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
if (Test-Path $zip)   { Remove-Item $zip -Force }
New-Item -ItemType Directory -Force -Path $stage | Out-Null

# -- 1. copy, with an explicit exclusion list ------------------------------
$excludeDirs = @("__pycache__", "_archive", "logs", "image_cache", "mirror_cache",
                 ".pytest_cache", ".ruff_cache", "scratch", ".venv", ".git")
$excludeFiles = @("*.db", "*.db-wal", "*.db-shm", "*.sqlite", "*.sqlite3",
                  "*.log", ".env", ".env.*", "hub.local.bat", "hub.local.bat.mytest",
                  "*.pyc", "test_*.py", "conftest.py",
                  "*service_account*.json", "*.pem", "*.key")

function Copy-Tree {
    param([string]$Src, [string]$Dst)
    $srcFull = (Resolve-Path -LiteralPath $Src).Path
    foreach ($f in (Get-ChildItem -LiteralPath $srcFull -Recurse -File -Force)) {
        $rel = $f.FullName.Substring($srcFull.Length).TrimStart([char]92)
        $parts = $rel -split "\\"
        $skip = $false
        if ($parts.Count -gt 1) {
            foreach ($seg in $parts[0..($parts.Count - 2)]) {
                if ($excludeDirs -contains $seg) { $skip = $true }
            }
        }
        foreach ($pat in $excludeFiles) { if ($f.Name -like $pat) { $skip = $true } }
        if ($skip) { continue }
        $target = Join-Path $Dst $rel
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
        Copy-Item -LiteralPath $f.FullName -Destination $target -Force
    }
}

Write-Host "Staging $Name"
Copy-Tree (Join-Path $repo "access-hub") (Join-Path $stage "access-hub")
Ok "access-hub/"
Copy-Tree (Join-Path $repo "Timesheet") (Join-Path $stage "Timesheet")
Ok "Timesheet/"
Copy-Tree (Join-Path $repo "deploy") (Join-Path $stage "deploy")
# Build-side tools and internal dev notes: not client files. access-hub\README.md
# is the developer README (dev `uvicorn --reload` instructions) and would
# contradict README-INSTALL.md if a client followed it.
foreach ($f in @("deploy\package-client.ps1", "deploy\build-web.ps1",
                 "deploy\client-README-INSTALL.md", "access-hub\README.md")) {
    $p = Join-Path $stage $f
    if (Test-Path $p) { Remove-Item $p -Force }
}
Ok "deploy/"
New-Item -ItemType Directory -Force -Path (Join-Path $stage "docs") | Out-Null
Copy-Item (Join-Path $repo "docs\RUNBOOK.md") (Join-Path $stage "docs\RUNBOOK.md") -Force
Ok "docs/RUNBOOK.md"
Copy-Item (Join-Path $here "client-README-INSTALL.md") (Join-Path $stage "README-INSTALL.md") -Force
Ok "README-INSTALL.md"

# Database upgrade kit: the client's DBMS_be.accdb needs the Hub schema changes
# (backup + verify + auto-rollback script, plain-language change list, SQL fallback).
$dbk = Join-Path $stage "Database Changes"
New-Item -ItemType Directory -Force -Path $dbk | Out-Null
foreach ($f in "README.md","upgrade_database.py","timeoff_seed_data.py","link_timeoff_tables.ps1","upgrade_database.bat","manual_changes.sql","CLIENT_DATABASE_CHANGES.md") {
    Copy-Item (Join-Path $repo "deploy\database-changes\$f") (Join-Path $dbk $f) -Force
}
Copy-Item (Join-Path $repo "access-hub\tools\add_invoice_tables_to_access.py") (Join-Path $dbk "add_invoice_tables_to_access.py") -Force   # a step of upgrade_database.py
Copy-Item (Join-Path $repo "access-hub\invoice_defaults.py") (Join-Path $dbk "invoice_defaults.py") -Force                                   # the starting rows that step seeds
Ok "Database Changes/"

# -- 2. verify the package before zipping ---------------------------------
Write-Host ""
Write-Host "Verifying"
$problems = 0

# 2a. required files present
$required = @(
    "access-hub\main.py", "access-hub\config.py", "access-hub\requirements.txt",
    "access-hub\access_schema.json", "access-hub\static\logo.png",
    "access-hub\templates\dashboard.html", "access-hub\templates\login.html",
    "Timesheet\routes.py", "Timesheet\db.py",
    "deploy\install.ps1", "deploy\run-hub.bat", "deploy\backup.ps1",
    "deploy\hub.local.bat.example", "deploy\vendor\nssm.exe",
    "deploy\webroot\index.html", "docs\RUNBOOK.md", "README-INSTALL.md"
)
foreach ($r in $required) {
    if (-not (Test-Path (Join-Path $stage $r))) { Fail "missing: $r"; $problems++ }
}
if ($problems -eq 0) { Ok "all required files present ($($required.Count) checked)" }

# 2b. no password-looking literals in shipped text files
$hits = @(Get-ChildItem -LiteralPath $stage -Recurse -File -Include *.ps1,*.bat,*.py,*.md,*.json |
    Select-String -Pattern "DASHBOARD_PASSWORD\s*=\s*\S" |
    Where-Object {
        $_.Line -notmatch "DASHBOARD_PASSWORD=(change-me|CHANGE-ME)" -and
        $_.Line -notmatch "getenv|environ|%DASHBOARD_PASSWORD%|pwPlain|DASHBOARD_PASSWORD=\$"
    })
if ($hits.Count -gt 0) {
    foreach ($h in $hits) { Fail "possible secret: $($h.Path.Substring($stage.Length)):$($h.LineNumber)  $($h.Line.Trim())" }
    $problems += $hits.Count
} else { Ok "no hard-coded dashboard password" }

# 2c-bis. every shipped PowerShell script must parse, and install.ps1 must not
# carry the space-in-path service bug back (plain 'cmd /c "<bat>"' makes cmd run
# "D:\project\Inventory" and stop at the space; the leading 'call' fixes it).
$psBad = 0
foreach ($ps in (Get-ChildItem -LiteralPath (Join-Path $stage "deploy") -Filter *.ps1 -File)) {
    $perr = $null
    [System.Management.Automation.Language.Parser]::ParseFile($ps.FullName, [ref]$null, [ref]$perr) | Out-Null
    if ($perr) {
        Fail "$($ps.Name) has $($perr.Count) parse error(s), first at line $($perr[0].Extent.StartLineNumber)"
        $psBad++
    }
}
$inst = Get-Content (Join-Path $stage "deploy\install.ps1") -Raw
if ($inst -notmatch '/c call') {
    Fail "install.ps1 registers the service without 'cmd /c call' - a repo path with a space will break the service"
    $psBad++
}
if ($inst -notmatch 'Get-UncForMappedPath') {
    Fail "install.ps1 has no mapped-drive -> UNC handling; a Z:\ database will be unreachable from the service"
    $psBad++
}
$problems += $psBad
if ($psBad -eq 0) { Ok "PowerShell scripts parse; installer has the space-path and mapped-drive fixes" }

# 2d. .bat files must be CRLF or cmd.exe mis-parses them
$batBad = 0
foreach ($bat in (Get-ChildItem -LiteralPath (Join-Path $stage "deploy") -File | Where-Object { $_.Name -like "*.bat*" })) {
    $bytes = [IO.File]::ReadAllBytes($bat.FullName)
    $lf = 0
    for ($i = 0; $i -lt $bytes.Length; $i++) {
        if ($bytes[$i] -eq 10 -and -not ($i -gt 0 -and $bytes[$i - 1] -eq 13)) { $lf++ }
    }
    if ($lf -gt 0) { Fail "$($bat.Name) has $lf bare-LF line ending(s); cmd.exe needs CRLF"; $batBad++ }
}
$problems += $batBad
if ($batBad -eq 0) { Ok "batch files are CRLF" }

# 2e. every local asset the app shell references actually exists
$webroot = Join-Path $stage "deploy\webroot"
$idx = Get-Content (Join-Path $webroot "index.html") -Raw
$assetBad = 0
foreach ($m in [regex]::Matches($idx, '(?:src|href)="(?!https?:|data:|//)/?([^"#?]+)"')) {
    $relAsset = $m.Groups[1].Value -replace "/", "\"
    if (-not (Test-Path -LiteralPath (Join-Path $webroot $relAsset))) {
        Fail "webroot/index.html references missing asset: $relAsset"; $assetBad++
    }
}
$problems += $assetBad
if ($assetBad -eq 0) { Ok "app shell assets resolve" }

# 2f. the Hub imports cleanly from the staged copy.
# Run it with LOG_DIR and the bytecode cache pointed OUTSIDE the stage, or the
# check itself writes logs\hub.log and __pycache__\ into the package.
$venvPy = Join-Path $repo ".venv\Scripts\python.exe"
if (Test-Path $venvPy) {
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("hubpkg-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    Push-Location (Join-Path $stage "access-hub")
    $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    $env:LOG_DIR = $tmp
    $env:PYTHONDONTWRITEBYTECODE = "1"
    $env:PYTHONPYCACHEPREFIX = $tmp
    $out = & $venvPy -c "import main; print('IMPORT_OK routes=%d' % len(main.app.routes))" 2>&1
    $code = $LASTEXITCODE
    Remove-Item Env:\LOG_DIR, Env:\PYTHONDONTWRITEBYTECODE, Env:\PYTHONPYCACHEPREFIX -ErrorAction SilentlyContinue
    $ErrorActionPreference = $prevEap
    Pop-Location
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    if ($code -ne 0 -or "$out" -notmatch "IMPORT_OK") {
        Fail "staged access-hub failed to import:"; Note "$out"; $problems++
    } else { Ok "staged Hub imports cleanly (routes: $(([regex]::Match("$out", 'routes=(\d+)')).Groups[1].Value))" }
} else {
    Note "no .venv - skipped the import check"
}

# 2g. LAST: sweep anything the checks above may have created, then confirm the
# package is clean. This must be the final check before zipping.
foreach ($d in @("logs", "__pycache__")) {
    Get-ChildItem -LiteralPath $stage -Recurse -Directory -Force -Filter $d -ErrorAction SilentlyContinue |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
}
$leaks = @(Get-ChildItem -LiteralPath $stage -Recurse -File -Force | Where-Object {
    $n = $_.Name
    if ($n -eq "hub.local.bat.example") { return $false }
    ($n -eq ".env") -or ($n -like ".env.*") -or ($n -like "hub.local.bat*") -or
    ($_.Extension -in @(".db", ".sqlite", ".sqlite3", ".log", ".pem", ".key", ".pyc"))
})
if ($leaks.Count -gt 0) {
    foreach ($l in $leaks) { Fail "sensitive/build file in package: $($l.FullName.Substring($stage.Length))" }
    $problems += $leaks.Count
} else { Ok "clean: no .env, secrets, databases, logs or .pyc" }

if ($problems -gt 0) {
    Write-Host ""
    Write-Host "$problems problem(s) found. ZIP not created." -ForegroundColor Red
    exit 1
}

# -- 3. zip ---------------------------------------------------------------
Write-Host ""
Compress-Archive -Path $stage -DestinationPath $zip -CompressionLevel Optimal
$mb = [Math]::Round((Get-Item $zip).Length / 1MB, 2)
$n  = (Get-ChildItem -LiteralPath $stage -Recurse -File).Count
Write-Host "Package ready." -ForegroundColor Green
Write-Host "  $zip  ($mb MB, $n files)"
Write-Host "  staged folder: $stage"
