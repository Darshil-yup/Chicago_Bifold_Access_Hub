<#
    make-seed.ps1 -- regenerate the installer's timesheet seed and the Hub-ready
    database backend, from the latest sources, WITHOUT touching either original.

    Inputs (never modified; copies are used):
      Timesheet\timesheet.db          the latest roster / roles / history
      production\DBMS_be.accdb        the Hub-ready Access backend (see
                                      access-hub\tools\prepare_production_db.py)

    Outputs (the seed is cleaned of dev test data by clean_seed.py first):
      deploy\installer\seed\timesheet.db
          Timesheet\timesheet.db with every worker's contact_id re-pointed at a
          real T_Contacts *Employee* row (dev ids collide with customers' job
          sites in the client's file). hub.spec bundles this as the seed.
      <OutBackend>\DBMS_be.accdb
          the production backend after the upgrade tool, i.e. stamped with the
          schema-version marker so the tool reports "nothing to do".

    The upgrade tool makes its own backup and verifies its work; the backup is
    left in a temp folder and removed once the output is verified.

        .\deploy\installer\make-seed.ps1 -OutBackend D:\handoff\Database
#>
param(
    [Parameter(Mandatory)] [string]$OutBackend,
    [string]$ProductionDb
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $PSCommandPath
$repo = Split-Path -Parent (Split-Path -Parent $here)
if (-not $ProductionDb) { $ProductionDb = Join-Path $repo "production\DBMS_be.accdb" }
$py = Join-Path $repo ".venv\Scripts\python.exe"
foreach ($p in @($ProductionDb, (Join-Path $repo "Timesheet\timesheet.db"), $py)) {
    if (-not (Test-Path $p)) { throw "missing: $p" }
}

$seedDir = Join-Path $here "seed"
New-Item -ItemType Directory -Force $seedDir, $OutBackend | Out-Null
$seed = Join-Path $seedDir "timesheet.db"
$db   = Join-Path $OutBackend "DBMS_be.accdb"
Copy-Item (Join-Path $repo "Timesheet\timesheet.db") $seed -Force
Copy-Item $ProductionDb $db -Force

# Strip the developer's test leftovers from the COPY (test jobs, change requests, lockouts, test punches and
# lines, the shared signing key) and bring its job list in line with this backend's Access list.
& $py (Join-Path $here "clean_seed.py") --seed $seed --backend $db
if ($LASTEXITCODE -ne 0) { throw "clean_seed.py failed ($LASTEXITCODE)" }

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("makeseed-" + [Guid]::NewGuid().ToString("N"))
& $py (Join-Path $repo "deploy\database-changes\upgrade_database.py") `
    --db $db --timesheet-db $seed --apply --yes `
    --backup-dir (Join-Path $tmp "backup") --report-dir (Join-Path $tmp "report")
if ($LASTEXITCODE -ne 0) { throw "upgrade tool failed ($LASTEXITCODE); output left unchanged only if it restored itself - inspect $db" }

# Prove it: a fresh preview must report nothing pending.
& $py (Join-Path $repo "deploy\database-changes\upgrade_database.py") `
    --db $db --timesheet-db $seed --report-dir (Join-Path $tmp "report2") | Out-Null
if ($LASTEXITCODE -ne 0) { throw "post-check found pending changes (exit $LASTEXITCODE)" }
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "seed   : $seed" -ForegroundColor Green
Write-Host "backend: $db"   -ForegroundColor Green
