<#
.SYNOPSIS
    Shares the database folder on THIS PC so the office PCs (and the Hub service)
    can use DBMS_be.accdb over the network, with the permissions Access needs.

    Run once, in an elevated PowerShell, on the PC (or file server) that holds
    the database. Preview first with -WhatIf.

.DESCRIPTION
    Access needs more than read/write on the file: every user must be able to
    CREATE and DELETE files in the same folder (that is how Access makes its
    DBMS_be.laccdb lock file). So this grants Modify on the FOLDER, both on the
    share and on NTFS, and turns off client-side caching for the share, which
    Microsoft recommends for multi-user Access.

    It does NOT touch the database file, firewall, or any existing share of the
    same name (it refuses to overwrite one).

.PARAMETER Folder
    The local folder holding DBMS_be.accdb, e.g. D:\Database

.PARAMETER Users
    Who may use the database: office staff and the Hub's service account, e.g.
    'CONTOSO\Office Staff','CONTOSO\hubservice'  or  '.\hubservice'.
    Avoid 'Everyone'; name the people or groups.

.PARAMETER ShareName
    Default: Database

.EXAMPLE
    .\share-database.ps1 -Folder D:\Database -Users 'CONTOSO\Office Staff','CONTOSO\hubservice' -WhatIf
    .\share-database.ps1 -Folder D:\Database -Users 'CONTOSO\Office Staff','CONTOSO\hubservice'
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [Parameter(Mandatory = $true)][string]$Folder,
    [Parameter(Mandatory = $true)][string[]]$Users,
    [string]$ShareName = "Database"
)

$ErrorActionPreference = "Stop"
function Ok($m)   { Write-Host "  [ ok ] $m" -ForegroundColor Green }
function Note($m) { Write-Host "         $m" -ForegroundColor DarkGray }

$id = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $id.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this in an ELEVATED PowerShell (Run as administrator)."
}
if (-not (Test-Path -LiteralPath $Folder -PathType Container)) { throw "Folder not found: $Folder" }
$Folder = (Resolve-Path -LiteralPath $Folder).Path
if ($Users | Where-Object { $_ -match '^(Everyone|Authenticated Users|Users)$' }) {
    Write-Warning "Granting a broad group access to the company database. Prefer named staff / groups."
}

$db = Get-ChildItem -LiteralPath $Folder -Filter "*.accdb" -File -ErrorAction SilentlyContinue
if (-not $db) { Write-Warning "No .accdb file in $Folder yet - sharing the folder anyway." }
else { Note "database(s) here: $($db.Name -join ', ')" }

$existing = Get-SmbShare -Name $ShareName -ErrorAction SilentlyContinue
if ($existing) {
    if ($existing.Path -ne $Folder) { throw "A share named '$ShareName' already exists for $($existing.Path). Choose another -ShareName." }
    Ok "share '$ShareName' already exists for this folder - only checking permissions"
}

foreach ($u in $Users) {
    if ($PSCmdlet.ShouldProcess("$Folder", "grant Modify (NTFS) to $u")) {
        & icacls $Folder /grant "${u}:(OI)(CI)M" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "icacls failed for '$u' (does that account exist?)" }
        Ok "NTFS Modify on the folder: $u"
    }
}

if (-not $existing) {
    if ($PSCmdlet.ShouldProcess("\\$env:COMPUTERNAME\$ShareName", "create SMB share (Change for: $($Users -join ', '), caching off)")) {
        New-SmbShare -Name $ShareName -Path $Folder -ChangeAccess $Users -CachingMode None | Out-Null
        Ok "share created"
    }
}

$unc = "\\$env:COMPUTERNAME\$ShareName"
Write-Host ""
Write-Host "Share path:  $unc"
if ($db) { Write-Host "Database:    $unc\$($db[0].Name)" }
Write-Host ""
Write-Host "Next:"
Write-Host "  * Office PCs: link the Access front-end to the UNC path above (Linked Table Manager), not a mapped drive letter."
Write-Host "  * Hub PC: if the database is on THIS PC, keep the Hub's path as the LOCAL path (e.g. $Folder\...);"
Write-Host "    use the UNC path only when the database lives on a different machine."
Write-Host "  * Check from any PC:  .\network-check.ps1 -HubUrl http://<hub-ip>:8000 -DatabasePath $unc\<file>.accdb"
