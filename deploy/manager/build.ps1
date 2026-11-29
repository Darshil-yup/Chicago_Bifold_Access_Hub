<# Builds dist\AccessHub-Manager.exe (one file). Run from anywhere. Does not package or deliver anything.
   Exits non-zero (and prints no "built" line) if pip, PyInstaller or the exe check fails. #>
param([string]$Spec = "")
$ErrorActionPreference = "Stop"
try {
    $here = Split-Path -Parent $PSCommandPath
    $repo = Split-Path -Parent (Split-Path -Parent $here)
    if (-not $Spec) { $Spec = Join-Path $here "manager.spec" }
    $py = Join-Path $repo ".venv\Scripts\python.exe"
    $exe = Join-Path $repo "dist\AccessHub-Manager.exe"
    if (-not (Test-Path -LiteralPath $py)) { throw "venv python not found: $py" }
    if (-not (Test-Path -LiteralPath $Spec)) { throw "spec file not found: $Spec" }

    & $py -m pip install --quiet -r (Join-Path $here "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "pip install failed (exit $LASTEXITCODE)" }

    if (Test-Path -LiteralPath $exe) { Remove-Item -LiteralPath $exe -Force }
    & $py -m PyInstaller --noconfirm --clean --distpath (Join-Path $repo "dist") --workpath (Join-Path $repo "build\manager") $Spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }

    if (-not (Test-Path -LiteralPath $exe)) { throw "build reported success but $exe is missing" }
    Write-Host "==> built $exe"
} catch {
    Write-Host "BUILD FAILED: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
