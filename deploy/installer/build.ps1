<#
    build.ps1 — one-command builder for the customer-facing installer.

    What it does, in order:

      1. Verifies the build tools: python venv, PyInstaller, Inno Setup's ISCC.
      2. Downloads nssm.exe into deploy\installer\vendor\ (cached; skipped
         on subsequent runs).
      3. Runs PyInstaller against deploy\installer\hub.spec, producing
         dist\access-hub\access-hub.exe and dist\access-hub\hub-first-run.exe.
      4. Runs ISCC against deploy\installer\AccessHub.iss, producing
         dist\installer\AccessHub-Setup-<version>.exe.

    Prints the final installer path when done. Run from the repo root or
    the deploy\installer folder -- either works.

        .\deploy\installer\build.ps1
        .\deploy\installer\build.ps1 -Version 1.2.3
        .\deploy\installer\build.ps1 -SkipInstaller     # just build the exe
#>
[CmdletBinding()]
param(
    [string]$Version = "1.0.0",
    [switch]$SkipInstaller,
    [switch]$Clean,
    # Fail the build unless the Access ODBC redistributable is bundled. Use this
    # for the build you hand to a client: it guarantees a true all-in-one,
    # zero-manual-step installer and refuses to produce one that would send the
    # customer off to install the driver by hand.
    [switch]$RequireDriver
)

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true

$here = Split-Path -Parent $PSCommandPath
$repo = Split-Path -Parent (Split-Path -Parent $here)
$dist = Join-Path $repo "dist"
$vendor = Join-Path $here "vendor"

function Say($msg, $colour = "Cyan") { Write-Host "==> $msg" -ForegroundColor $colour }
function Fail($msg) { Write-Host "!!  $msg" -ForegroundColor Red; exit 1 }

# ── 1. tools ──────────────────────────────────────────────────────────────
Say "checking build tools"

$venvPy = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Fail "Missing $venvPy. Create a venv and install requirements first: " +
         "python -m venv .venv; .\\.venv\\Scripts\\pip install -r access-hub\\requirements.txt pyinstaller"
}

& $venvPy -m PyInstaller --version 2>$null > $null
if ($LASTEXITCODE -ne 0) {
    Say "installing PyInstaller into the venv" "DarkYellow"
    & $venvPy -m pip install --upgrade pyinstaller
    if ($LASTEXITCODE -ne 0) { Fail "PyInstaller install failed." }
}

$iscc = Get-Command iscc.exe -ErrorAction SilentlyContinue
if (-not $iscc -and -not $SkipInstaller) {
    # Inno Setup installs per-machine (Program Files) or per-user (LocalAppData).
    $guess = @(
        "C:\Program Files (x86)\Inno Setup 6\iscc.exe",
        "C:\Program Files\Inno Setup 6\iscc.exe",
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\iscc.exe")
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($guess) {
        $iscc = @{ Source = $guess }
    } else {
        Fail "Inno Setup 6 (iscc.exe) not found on PATH. Install it from " +
             "https://jrsoftware.org/isdl.php or pass -SkipInstaller."
    }
}

# ── 2. vendored nssm ──────────────────────────────────────────────────────
$nssmExe = Join-Path $vendor "nssm.exe"
if (-not (Test-Path $nssmExe)) {
    Say "downloading nssm.exe"
    New-Item -ItemType Directory -Path $vendor -Force | Out-Null
    $zip = Join-Path $env:TEMP "nssm-2.24.zip"
    Invoke-WebRequest -Uri "https://nssm.cc/release/nssm-2.24.zip" -OutFile $zip -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath $env:TEMP -Force
    Copy-Item -Path (Join-Path $env:TEMP "nssm-2.24\win64\nssm.exe") -Destination $nssmExe -Force
    Remove-Item $zip -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $env:TEMP "nssm-2.24") -Recurse -Force -ErrorAction SilentlyContinue
} else {
    Say "using cached nssm.exe" "DarkGray"
}

# ── 2b. Access ODBC redistributable (optional but recommended) ────────────
# Microsoft does not offer a stable direct-download URL (the download page is
# a redirect wall), so this file is placed by hand once and cached. When it is
# present the installer bundles it and installs the driver silently; when it is
# absent the installer still builds and the wizard links the customer out.
$aceRedist = Join-Path $vendor "AccessDatabaseEngine_X64.exe"
if (Test-Path $aceRedist) {
    # Never bundle a damaged or tampered driver installer: a partial download or a
    # swapped file is exactly how the Access engine got "corrupted" on a past
    # client install. It must carry a valid Microsoft Authenticode signature.
    $sig = Get-AuthenticodeSignature $aceRedist
    if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "Microsoft") {
        Fail "vendor\AccessDatabaseEngine_X64.exe is not a validly Microsoft-signed file (status: $($sig.Status)). Re-download it from Microsoft."
    }
    if ((Get-Item $aceRedist).Length -lt 50MB) {
        Fail "vendor\AccessDatabaseEngine_X64.exe is suspiciously small ($([math]::Round((Get-Item $aceRedist).Length/1MB,1)) MB) - a partial download? Re-download it."
    }
    Say "bundling the Access ODBC driver, Microsoft signature valid (all-in-one, hands-off, install-only-if-missing)" "Green"
} else {
    Write-Host ""
    Write-Host "  ##############################################################" -ForegroundColor Red
    Write-Host "  #  NOT AN ALL-IN-ONE INSTALLER                               #" -ForegroundColor Red
    Write-Host "  #  vendor\AccessDatabaseEngine_X64.exe is MISSING.           #" -ForegroundColor Red
    Write-Host "  ##############################################################" -ForegroundColor Red
    Write-Host "  This build will still work, BUT if the target PC does not already" -ForegroundColor Yellow
    Write-Host "  have the Access ODBC driver, the customer will be asked to install" -ForegroundColor Yellow
    Write-Host "  it by hand. DO NOT ship this build to a client." -ForegroundColor Yellow
    Write-Host ""
    Write-Host "  To make it all-in-one (one file, zero manual steps):" -ForegroundColor Yellow
    Write-Host "   1. Download the 64-bit 'Microsoft Access Database Engine 2016" -ForegroundColor Yellow
    Write-Host "      Redistributable': https://www.microsoft.com/en-us/download/details.aspx?id=54920" -ForegroundColor Yellow
    Write-Host "   2. Save it as: $aceRedist" -ForegroundColor Yellow
    Write-Host "   3. Rebuild with:  .\deploy\installer\build.ps1 -RequireDriver" -ForegroundColor Yellow
    Write-Host ""
    if ($RequireDriver) {
        Fail "Refusing to build a client installer without the bundled Access driver (-RequireDriver was set)."
    }
}

# ── 3. PyInstaller ────────────────────────────────────────────────────────
if ($Clean -and (Test-Path (Join-Path $dist "access-hub"))) {
    Say "cleaning previous dist\access-hub"
    Remove-Item (Join-Path $dist "access-hub") -Recurse -Force
}

Say "running PyInstaller (this takes a minute or two on first run)"
# --clean is a store-true flag, so it must be present or absent -- never
# "--clean:False". Build the argument list and add it only when -Clean is set.
$pyiArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--distpath", $dist,
    "--workpath", (Join-Path $dist "_build")
)
if ($Clean) { $pyiArgs += "--clean" }
$pyiArgs += (Join-Path $here "hub.spec")

Push-Location $repo
try {
    & $venvPy @pyiArgs
    if ($LASTEXITCODE -ne 0) { Fail "PyInstaller returned $LASTEXITCODE." }
} finally { Pop-Location }

if (-not (Test-Path (Join-Path $dist "access-hub\access-hub.exe"))) {
    Fail "PyInstaller did not produce access-hub.exe -- check dist\_build\hub\warn-hub.txt."
}
Say "built dist\access-hub\access-hub.exe" "Green"

# Stage the loose webroot so the installer ships it as files the app reads at
# runtime (WEBROOT_DIR), and so update modules can patch it without a new exe.
$webrootSrc = Join-Path $repo "deploy\webroot"
$webrootDst = Join-Path $dist "access-hub\webroot"
if (Test-Path $webrootSrc) {
    Say "staging deploy\webroot -> dist\access-hub\webroot"
    if (Test-Path $webrootDst) { Remove-Item $webrootDst -Recurse -Force }
    Copy-Item $webrootSrc $webrootDst -Recurse
} else {
    Write-Host "  [warn] deploy\webroot missing; PWA will not be served." -ForegroundColor Yellow
}

# Stamp the installed version so the updater knows what it is upgrading.
# Write VERSION as UTF-8 WITHOUT a BOM. Set-Content -Encoding utf8 on Windows
# PowerShell 5.1 prepends a BOM, which the updater's version reader would see
# as a stray U+FEFF and fail to parse. WriteAllText with UTF8Encoding($false)
# guarantees a clean, BOM-less file.
[System.IO.File]::WriteAllText((Join-Path $dist "access-hub\VERSION"), $Version, (New-Object System.Text.UTF8Encoding($false)))
Say "stamped VERSION=$Version"

if ($SkipInstaller) {
    Say "done (installer skipped)" "Green"
    exit 0
}

# ── 4. Inno Setup ─────────────────────────────────────────────────────────
Say "running Inno Setup"
$installerOut = Join-Path $dist "installer"
New-Item -ItemType Directory -Path $installerOut -Force | Out-Null

& $iscc.Source "/DHubVersion=$Version" (Join-Path $here "AccessHub.iss")
if ($LASTEXITCODE -ne 0) { Fail "Inno Setup returned $LASTEXITCODE." }

$out = Join-Path $installerOut "AccessHub-Setup-$Version.exe"
if (Test-Path $out) {
    Say "built $out" "Green"
    Say "file size: $([math]::Round((Get-Item $out).Length / 1MB, 1)) MB" "DarkGray"
} else {
    Fail "ISCC finished but the expected installer file is missing: $out"
}
