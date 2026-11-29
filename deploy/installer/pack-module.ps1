<#
    pack-module.ps1 — assemble a .hubpkg update module for the Access Hub.

    Examples:
      .\deploy\installer\pack-module.ps1 -Version 1.1.0 -MinVersion 1.0.0 -Include webroot
      .\deploy\installer\pack-module.ps1 -Version 1.2.0 -MinVersion 1.1.0 -Include exe,migrations
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string]$Version,
    [Parameter(Mandatory)] [string]$MinVersion,
    [Parameter(Mandatory)] [string[]]$Include,
    [string]$Description = "",
    [string]$VendorFile = "nssm.exe",
    [string]$MigrationsDir
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $PSCommandPath
$repo = Split-Path -Parent (Split-Path -Parent $here)
$dist = Join-Path $repo "dist"
$venvPy = Join-Path $repo ".venv\Scripts\python.exe"

function Say($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Sha($path) {
    & $venvPy -c "import sys; sys.path.insert(0, r'$here'); from hub_update.verify import sha256_tree; from pathlib import Path; print(sha256_tree(Path(r'$path')))"
}

$stage = Join-Path $env:TEMP ("hubpkg-" + [guid]::NewGuid())
$payload = Join-Path $stage "payload"
New-Item -ItemType Directory -Path $payload -Force | Out-Null
$components = @()

foreach ($comp in $Include) {
    switch ($comp) {
        "webroot" {
            $src = Join-Path $repo "deploy\webroot"
            Copy-Item $src (Join-Path $payload "webroot") -Recurse
            $components += @{ type="webroot"; action="replace-tree"; sha256=(Sha (Join-Path $payload "webroot")) }
        }
        "resources" {
            # Author drops files under deploy\installer\module-src\resources first.
            $src = Join-Path $here "module-src\resources"
            Copy-Item $src (Join-Path $payload "resources") -Recurse
            $components += @{ type="resources"; action="merge-tree"; sha256=(Sha (Join-Path $payload "resources")) }
        }
        "exe" {
            Say "building access-hub.exe"
            & (Join-Path $here "build.ps1") -Version $Version -SkipInstaller
            Copy-Item (Join-Path $dist "access-hub\access-hub.exe") (Join-Path $payload "access-hub.exe")
            $components += @{ type="exe"; action="replace-file"; target="access-hub.exe"; sha256=(Sha (Join-Path $payload "access-hub.exe")) }
        }
        "vendor" {
            Copy-Item (Join-Path $here "vendor\$VendorFile") (Join-Path $payload $VendorFile)
            $components += @{ type="vendor"; action="replace-file"; target=$VendorFile; sha256=(Sha (Join-Path $payload $VendorFile)) }
        }
        "migrations" {
            $src = if ($MigrationsDir) { $MigrationsDir } else { Join-Path $here "module-src\migrations" }
            Copy-Item $src (Join-Path $payload "migrations") -Recurse
            $components += @{ type="migrations"; action="run"; sha256=(Sha (Join-Path $payload "migrations")) }
        }
        default { throw "unknown component '$comp'" }
    }
}

$manifest = [ordered]@{
    schema = 1; product = "chicago-bifold-hub"; version = $Version;
    min_version = $MinVersion; description = $Description;
    created = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ");
    components = $components
}
$manifestPath = Join-Path $stage "manifest.json"
$manifestJson = $manifest | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText($manifestPath, $manifestJson, (New-Object System.Text.UTF8Encoding($false)))

$outDir = Join-Path $dist "modules"; New-Item -ItemType Directory -Path $outDir -Force | Out-Null
$out = Join-Path $outDir "AccessHub-Update-$Version.hubpkg"
if (Test-Path $out) { Remove-Item $out -Force }
$outZip = Join-Path $outDir "AccessHub-Update-$Version.zip"
if (Test-Path $outZip) { Remove-Item $outZip -Force }
Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $outZip
Move-Item $outZip $out
Remove-Item $stage -Recurse -Force
Say "built $out ($([math]::Round((Get-Item $out).Length / 1MB, 2)) MB)"
