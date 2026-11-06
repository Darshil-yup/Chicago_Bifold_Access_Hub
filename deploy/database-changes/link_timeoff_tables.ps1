<#
.SYNOPSIS
    Links the new time-off tables (and refreshes the links to changed ones) into the Access FRONT-END so they show in the navigation pane.

.DESCRIPTION
    The upgrade adds the time-off, email, Hub-settings and follow-up tables (T_Timeoff_*, T_Email_*, T_Hub_Settings, T_Followup_*) to the BACK-END
    (DBMS_be.accdb). The front-end (DBMS.accdb) only shows tables it has linked, so the new ones
    do not appear until they are linked. This does that, the same as
    External Data > New Data Source > Database > Access > "Link to the data source".

    * Reads the back-end path from the front-end's existing link to T_Contacts, so the new links
      point at exactly the same file (UNC or drive letter, as the others do).
    * Links only the tables that are not linked yet; running it twice is harmless.
    * Takes a timestamped backup of the front-end first, and refuses if the front-end is open.
    * Works through DAO (the Access Database Engine), so no Access window opens and no startup
      macro or login form runs.

.PARAMETER FrontEnd
    Full path to the front-end, e.g. Z:\Database\DBMS.accdb

.PARAMETER Preview
    Show what would be linked, change nothing.

.EXAMPLE
    .\link_timeoff_tables.ps1 -FrontEnd Z:\Database\DBMS.accdb -Preview
    .\link_timeoff_tables.ps1 -FrontEnd Z:\Database\DBMS.accdb
#>
param(
    [Parameter(Mandatory = $true)][string]$FrontEnd,
    [switch]$Preview
)
$ErrorActionPreference = "Stop"
# Every table the upgrade adds. The front-end only shows tables it has linked.
$Tables = "T_Timeoff_logs", "T_Timeoff_AbsenceType", "T_Timeoff_Type", "T_Timeoff_ApprovalStatus",
          "T_Timeoff_Balances", "T_Timeoff_Policy",
          "T_Email_AlertRules", "T_Email_Templates", "T_Email_Mailboxes", "T_Email_Settings", "T_Email_Secrets",
          "T_Hub_Settings", "T_Email_Outbox",
          "T_Followup_Schedules", "T_Followup_Settings", "T_Followup_SendLog",
          "T_Timesheet_Weeks", "T_Timesheet_AccessRoles", "T_Timesheet_AccessUsers"
# Existing tables that got new columns: their links are refreshed so the columns appear.
$Changed = "T_Contacts", "T_Inquiry", "T_AppUsers", "T_TimeSheetDetails", "T_TimeSheetClocking", "T_TimeSheetList"

if (-not (Test-Path -LiteralPath $FrontEnd)) { throw "Front-end not found: $FrontEnd" }
$FrontEnd = (Resolve-Path -LiteralPath $FrontEnd).Path
$lock = [IO.Path]::ChangeExtension($FrontEnd, ".laccdb")
if ((Test-Path -LiteralPath $lock) -and ((Get-Item -LiteralPath $lock).Length -gt 0)) {
    throw "$([IO.Path]::GetFileName($lock)) shows the front-end is open. Close Access on every PC, then run this again."
}

try { $dbe = New-Object -ComObject DAO.DBEngine.120 }
catch { throw "The Access Database Engine (DAO) is not available to this PowerShell. Use the manual steps in README.md instead." }

$db = $dbe.OpenDatabase($FrontEnd, $false, $false)
try {
    $have = @{}
    foreach ($td in $db.TableDefs) { $have[$td.Name] = $td }
    if (-not $have.ContainsKey("T_Contacts") -or -not $have["T_Contacts"].Connect) {
        throw "T_Contacts is not a linked table in this file, so the back-end cannot be found. Is this the front-end?"
    }
    $connect = $have["T_Contacts"].Connect            # e.g. ;DATABASE=Z:\Database\DBMS_be.accdb
    Write-Host "Front-end : $FrontEnd"
    Write-Host "Back-end  : $($connect -replace '^;?DATABASE=','')"

    $todo = $Tables | Where-Object { -not $have.ContainsKey($_) }
    foreach ($t in $Tables) { if ($have.ContainsKey($t)) { Write-Host "  already linked: $t" } }
    # Columns added to the back-end later (e.g. ApprovalStatus_ID) only appear in the front-end once an
    # existing link is refreshed, so every time-off table and T_Contacts is refreshed too.
    $refresh = @($Tables + $Changed) | Where-Object { $have.ContainsKey($_) }
    if ($Preview) {
        $todo | ForEach-Object { Write-Host "  would link: $_" }
        $refresh | ForEach-Object { Write-Host "  would refresh link: $_" }
        Write-Host "Preview only - nothing changed."; return
    }
    if (-not $todo -and -not $refresh) { Write-Host "Nothing to do."; return }

    $backup = $FrontEnd -replace '\.accdb$', ".backup-$(Get-Date -Format yyyyMMdd-HHmmss).accdb"
    Copy-Item -LiteralPath $FrontEnd -Destination $backup
    Write-Host "Backup    : $backup"

    foreach ($t in $refresh) {
        $have[$t].RefreshLink()
        Write-Host "  refreshed: $t"
    }
    foreach ($t in $todo) {
        $td = $db.CreateTableDef($t)
        $td.Connect = $connect
        $td.SourceTableName = $t
        $db.TableDefs.Append($td)
        Write-Host "  LINKED: $t"
    }
    $db.TableDefs.Refresh()
    $ok = $Tables | Where-Object { try { $null = $db.TableDefs.Item($_); $true } catch { $false } }
    if (@($ok).Count -ne $Tables.Count) { throw "Verification failed: not every table is linked." }
    Write-Host "Done. Open the front-end: the new T_Timeoff, T_Email, T_Hub and T_Followup tables are in the navigation pane."
}
finally {
    $db.Close()
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($db)
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($dbe)
}
