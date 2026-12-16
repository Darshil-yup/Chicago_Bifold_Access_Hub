<#
    package-delivery.ps1 -- assemble the folder + zip you send to the client.

        dist\ClientDelivery-<ver>\
          README-START-HERE.md
          AccessHub-Setup-<ver>.exe          (the one-file installer)
          INSTALL-GUIDE.md
          Database Changes\                  (standalone Upgrade-Database.exe + notes)
          Database Backend\DBMS_be.accdb     (Hub-ready copy; from make-seed.ps1)
          SHA256SUMS.txt
        dist\ClientDelivery-<ver>.zip

    Order of operations (each step is idempotent):
        .\deploy\installer\make-seed.ps1 -OutBackend dist\ClientDelivery-<ver>\"Database Backend"
        .\deploy\installer\build.ps1 -Version <ver> -RequireDriver
        .\deploy\installer\package-delivery.ps1 -Version <ver>
#>
param(
    [string]$Version = "1.2.0",
    # Leave the 270 MB database out of the folder and the zip (the client already has its own file;
    # setup upgrades it in place). Use this for every normal update.
    [switch]$NoBackend
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $PSCommandPath
$repo = Split-Path -Parent (Split-Path -Parent $here)
$dist = Join-Path $repo "dist"
$py   = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $dist "ClientDelivery-$Version"
$backend = Join-Path $root "Database Backend"
$dbk  = Join-Path $root "Database Changes"
function Ok($m)   { Write-Host "  [ ok ] $m" -ForegroundColor Green }
function Fail($m) { Write-Host "  [FAIL] $m" -ForegroundColor Red; exit 1 }

$setup = Join-Path $dist "installer\AccessHub-Setup-$Version.exe"
if (-not (Test-Path $setup)) { Fail "installer not built: $setup (run build.ps1 -Version $Version -RequireDriver)" }
if (-not $NoBackend -and -not (Test-Path (Join-Path $backend "DBMS_be.accdb"))) { Fail "no backend at '$backend' (run make-seed.ps1 -OutBackend ..., or pass -NoBackend)" }

# Fresh folder, but keep the backend that make-seed produced (it is 270 MB).
Get-ChildItem $root -Force | Where-Object { $NoBackend -or $_.Name -ne "Database Backend" } | Remove-Item -Recurse -Force
New-Item -ItemType Directory -Force $dbk | Out-Null

# ── installer + docs ──────────────────────────────────────────────────────
Copy-Item $setup (Join-Path $root "AccessHub-Setup-$Version.exe")
Ok "installer"
$startHere = (Get-Content (Join-Path $here "delivery\README-START-HERE.md") -Raw).Replace("{{VERSION}}", $Version)
if ($NoBackend) { $startHere = ($startHere -split "`r?`n" | Where-Object { $_ -notmatch 'Database Backend' }) -join "`r`n" }
$startHere |
    Set-Content (Join-Path $root "README-START-HERE.md") -Encoding UTF8
(Get-Content (Join-Path $here "CLIENT-INSTALL.md") -Raw) -replace 'AccessHub-Setup-\d+\.\d+\.\d+\.exe', "AccessHub-Setup-$Version.exe" |
    Set-Content (Join-Path $root "INSTALL-GUIDE.md") -Encoding UTF8
# The go-live checklist for the quote follow-up emails and the new timesheet/clock features, and the
# questions it refers to. Both are written for the client's owner/office together with the developer.
foreach ($doc in "GO-LIVE-CHECKLIST.md", "CLIENT-MEETING-QUESTIONS.md") {
    $src = Join-Path $repo "docs\$doc"
    if (Test-Path $src) { Copy-Item $src (Join-Path $root $doc) }
}
if (-not $NoBackend) { Copy-Item (Join-Path $here "delivery\DATABASE-BACKEND-README.md") (Join-Path $backend "README.md") }
Copy-Item (Join-Path $here "delivery\DATABASE-CHANGES-README.md") (Join-Path $dbk "README.md")
Copy-Item (Join-Path $repo "deploy\database-changes\CLIENT_DATABASE_CHANGES.md") $dbk
Copy-Item (Join-Path $repo "deploy\database-changes\manual_changes.sql") $dbk
# Everything about moving to the main database: the link script, the complete change list, the runbook, and the one-document PDF of every
# change since day 1 (built from the same statements the upgrade tool runs, so it cannot drift from it).
Copy-Item (Join-Path $repo "deploy\database-changes\link_timeoff_tables.ps1") $dbk
Copy-Item (Join-Path $repo "docs\ACCESS-DATABASE-CHANGES-LIST.md") $dbk
Copy-Item (Join-Path $here "delivery\MOVE-TO-MAIN-DATABASE.md") (Join-Path $root "MOVE-TO-MAIN-DATABASE.md")
& $py (Join-Path $repo "deploy\database-changes\make_changes_pdf.py") (Join-Path $root "Access-Database-Changes-Day1-to-Latest.pdf") | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "could not build the database-changes PDF" }
Ok "documents"

# ── standalone, no-Python database upgrade tool ───────────────────────────
$tool = Join-Path $dbk "Upgrade-Database.exe"
$tmp = Join-Path $dist "_dbtool"
if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
# PyInstaller logs to stderr; PowerShell 5.1 treats that as a terminating error
# under 'Stop', so relax it for this one native call and judge by exit code.
$ErrorActionPreference = "Continue"
& $py -m PyInstaller --noconfirm --onefile --console --uac-admin --name "Upgrade-Database" `
    --paths (Join-Path $repo "deploy\database-changes") --paths (Join-Path $repo "access-hub\tools") --hidden-import pyodbc --hidden-import upgrade_database --hidden-import timeoff_seed_data --hidden-import add_invoice_tables_to_access --paths (Join-Path $repo "access-hub") --hidden-import invoice_defaults `
    --exclude-module tkinter `
    --distpath (Join-Path $tmp "out") --workpath (Join-Path $tmp "build") --specpath $tmp `
    (Join-Path $here "db_upgrade_cli.py") *> $null
$ErrorActionPreference = "Stop"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path (Join-Path $tmp "out\Upgrade-Database.exe"))) { Fail "could not build Upgrade-Database.exe" }
Copy-Item (Join-Path $tmp "out\Upgrade-Database.exe") $tool
Remove-Item $tmp -Recurse -Force
Ok "Upgrade-Database.exe ($([math]::Round((Get-Item $tool).Length/1MB,1)) MB)"

# ── Data Merge: copy rows from test databases into the main one ───────────
$merge = Join-Path $root "Data Merge"
New-Item -ItemType Directory -Force (Join-Path $merge "incoming"), (Join-Path $merge "destination"), (Join-Path $merge "reports") | Out-Null
$tmp = Join-Path $dist "_mergetool"
if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
$ErrorActionPreference = "Continue"
& $py -m PyInstaller --noconfirm --onefile --console --name "Merge-Databases" `
    --paths (Join-Path $repo "deploy\database-changes") --paths $repo --paths (Join-Path $repo "access-hub") --hidden-import pyodbc `
    --hidden-import merge_history --hidden-import sync_writer --hidden-import resolvers --hidden-import config --hidden-import Timesheet.weeks `
    --hidden-import Timesheet.import_workbook --collect-submodules openpyxl --exclude-module tkinter `
    --distpath (Join-Path $tmp "out") --workpath (Join-Path $tmp "build") --specpath $tmp `
    (Join-Path $repo "deploy\database-changes\merge_databases.py") *> $null
$ErrorActionPreference = "Stop"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path (Join-Path $tmp "out\Merge-Databases.exe"))) { Fail "could not build Merge-Databases.exe" }
Copy-Item (Join-Path $tmp "out\Merge-Databases.exe") (Join-Path $merge "Merge-Databases.exe")
Remove-Item $tmp -Recurse -Force
Copy-Item (Join-Path $here "delivery\DATA-MERGE-README.md") (Join-Path $merge "README.md")
Set-Content (Join-Path $merge "incoming\PUT-THE-FILES-TO-COPY-FROM-HERE.txt") -Encoding UTF8 -Value @(
    "Put the database files to copy FROM in this folder: Access files (.accdb, .mdb) and/or SQLite files (.db).",
    "Then run Merge-Databases.exe (one folder up). It shows a preview first and changes nothing until you say YES.")
Set-Content (Join-Path $merge "destination\where-is-the-main-database.txt") -Encoding UTF8 -Value @(
    "# Add ONE line below (without the #): the full path of the database to copy INTO. For the first run use a COPY of the main database.",
    "# Example:  D:\Data Merge\main-copy.accdb")
Ok "Data Merge\Merge-Databases.exe ($([math]::Round((Get-Item (Join-Path $merge 'Merge-Databases.exe')).Length/1MB,1)) MB)"

# ── fingerprints ──────────────────────────────────────────────────────────
$lines = Get-ChildItem $root -Recurse -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } | ForEach-Object {
    $h = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower()
    "$h  " + $_.FullName.Substring($root.Length + 1)
}
[IO.File]::WriteAllText((Join-Path $root "SHA256SUMS.txt"), (($lines -join "`r`n") + "`r`n"), (New-Object Text.UTF8Encoding($false)))
Ok "SHA256SUMS.txt"

# ── zip (python's zipfile: forward-slash entries, no 2 GB limit surprises) ──
$zip = Join-Path $dist "ClientDelivery-$Version.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
$code = @"
import os, sys, zipfile
root, zip_path = sys.argv[1], sys.argv[2]
base = os.path.basename(root)
with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for d, _, files in os.walk(root):
        for f in sorted(files):
            full = os.path.join(d, f)
            z.write(full, os.path.join(base, os.path.relpath(full, root)))
"@
& $py -c $code $root $zip
if ($LASTEXITCODE -ne 0) { Fail "zip failed" }
Ok "zip: $zip ($([math]::Round((Get-Item $zip).Length/1MB,1)) MB)"
Write-Host "folder: $root" -ForegroundColor Cyan
