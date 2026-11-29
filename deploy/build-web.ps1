#Requires -Version 5.1
<#
    Build the worker web app and stage it into deploy/webroot/ (git-tracked).

    Run this on a DEV machine with Node 20+ installed. The Hub PC never needs
    Node - it just serves deploy/webroot/. After running, commit the result:

        git add deploy/webroot ; git commit -m "chore(deploy): rebuild worker web bundle"

    -SkipInstall   skip "npm ci" (use when node_modules is already current)
#>
param([switch]$SkipInstall)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
$fe   = Join-Path $repo "inventory\frontend"
$web  = Join-Path $here "webroot"
$dist = Join-Path $fe "dist"

if (-not (Test-Path (Join-Path $fe "package.json"))) {
    throw "inventory/frontend not found at $fe"
}

Push-Location $fe
try {
    if (-not $SkipInstall) {
        Write-Host "==> npm ci"
        npm ci
        if (-not $?) { throw "npm ci failed" }
    }
    # EXPO_NO_DOTENV=1: do NOT load inventory/frontend/.env. That file sets
    # EXPO_PUBLIC_HUB_URL to a dev LAN address; letting it into a production
    # bundle would hard-code an absolute Hub URL and break same-origin
    # serving. With no env override, lib/api.ts falls back to '' (relative).
    Write-Host "==> expo export (web, static; no .env)"
    $env:EXPO_NO_DOTENV = "1"
    npx expo export --platform web
    if (-not $?) { throw "expo export failed" }
}
finally {
    Remove-Item Env:\EXPO_NO_DOTENV -ErrorAction SilentlyContinue
    Pop-Location
}

if (-not (Test-Path (Join-Path $dist "index.html"))) {
    throw "expo export produced no dist/index.html at $dist"
}

Write-Host "==> staging $dist -> $web"
if (-not (Test-Path $web)) { New-Item -ItemType Directory -Path $web | Out-Null }
robocopy $dist $web /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
# robocopy exit codes < 8 are success (0-7); >= 8 is a real failure
if ($LASTEXITCODE -ge 8) { throw "robocopy failed with code $LASTEXITCODE" }
$global:LASTEXITCODE = 0

New-Item -ItemType File -Force -Path (Join-Path $web ".gitkeep") | Out-Null

Write-Host ""
Write-Host "Done. Review and commit:"
Write-Host "    git add deploy/webroot"
Write-Host "    git commit -m `"chore(deploy): rebuild worker web bundle`""
