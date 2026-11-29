; ============================================================================
;  Chicago BiFold Access Hub — Inno Setup script
;
;  Produces `AccessHub-Setup-<version>.exe`, a one-click installer for a
;  customer's Windows PC. What it does:
;
;    * copies the PyInstaller bundle (dist/access-hub/) under Program Files
;    * bundles nssm.exe so the Hub runs as a real Windows service
;    * registers the service on install and starts it
;    * opens TCP 8000 in the Windows Firewall for LAN access
;    * writes a first-run flag so the wizard runs once for the customer
;    * drops Start-menu and desktop shortcuts (Dashboard, Re-run setup, Uninstall)
;
;    * installs the Access ODBC driver silently, ONLY when it is missing
;      (when the redistributable is bundled in vendor\)
;    * ships hub-db-upgrade.exe + the database-change notes, and the setup
;      wizard offers the one-time database upgrade (auto-backup, auto-rollback)
;
;  What it does NOT do:
;
;    * install Python -- the bundle carries its own
;    * touch the customer's database without asking and without a backup
;
;  Build (from a Developer Command Prompt or with ISCC on PATH):
;
;      iscc /DHubVersion=1.0.0 deploy\installer\AccessHub.iss
;
;  Prereqs on the build machine: Inno Setup 6, a `dist\access-hub` folder
;  produced by the PyInstaller step, and a `deploy\installer\vendor\nssm.exe`.
; ============================================================================

#ifndef HubVersion
  #define HubVersion "1.0.0"
#endif

#define HubName "Chicago BiFold Access Hub"
#define HubPublisher "Chicago BiFold"
#define HubServiceName "ChicagoAccessHub"
#define HubExe "access-hub.exe"
#define HubWizardExe "hub-first-run.exe"
#define HubUpdateExe "hub-update.exe"
#define HubDbUpgradeExe "hub-db-upgrade.exe"
#define HubPort "8000"

; The Microsoft Access Database Engine 2016 redistributable. When present in
; vendor\, the installer bundles it and installs it silently before the wizard
; runs, so the customer never has to fetch the ODBC driver by hand. When it is
; absent the installer still builds; the wizard then detects the missing driver
; and links the customer to Microsoft's download page.
#define AceRedist "vendor\AccessDatabaseEngine_X64.exe"
#define HaveAce FileExists(AddBackslash(SourcePath) + AceRedist)

[Setup]
AppId={{A0BC9D1E-6F84-4A0F-9F79-6D3B3C7F1F4C}
AppName={#HubName}
AppVersion={#HubVersion}
AppPublisher={#HubPublisher}
AppPublisherURL=https://chicagobifold.com
DefaultDirName={autopf}\{#HubName}
DefaultGroupName={#HubName}
DisableProgramGroupPage=yes
OutputBaseFilename=AccessHub-Setup-{#HubVersion}
OutputDir=..\..\dist\installer
Compression=lzma2/ultra64
SolidCompression=yes
; Program Files needs administrator rights; the service registration below
; is what actually requires elevation, so we force it here rather than
; letting a non-admin get halfway through and stall on the service step.
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#HubName}
UninstallDisplayIcon={app}\hub.ico
SetupIconFile=assets\hub.ico
; A minimum supported Windows: the Hub runs a lot of Windows service and
; NTLM plumbing that pre-Windows 10 does not necessarily have.
MinVersion=10.0
WizardStyle=modern
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
; The bundled Hub bundle (built by PyInstaller). One line handles the entire
; directory tree, so a new template or static asset picked up by the spec
; is not something we have to remember to list here too.
Source: "..\..\dist\access-hub\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; nssm — bundled so the customer never has to download it. Vendored under
; deploy\installer\vendor\; the build script downloads it once and caches it.
Source: "vendor\nssm.exe"; DestDir: "{app}"; Flags: ignoreversion

; Company logo icon. The dashboard shortcuts are URL shortcuts, which take their
; icon from a file on disk, so it must be installed (not just used for Setup itself).
Source: "assets\hub.ico"; DestDir: "{app}"; Flags: ignoreversion

#if HaveAce
; The Access ODBC redistributable, dropped into {tmp} so it installs during
; setup and is not left behind under Program Files afterwards.
Source: "{#AceRedist}"; DestDir: "{tmp}"; DestName: "AccessDatabaseEngine_X64.exe"; Flags: deleteafterinstall
#endif

; The install guide, so IT can find it on the installed machine.
Source: "CLIENT-INSTALL.md"; DestDir: "{app}"; DestName: "README.md"; Flags: ignoreversion

; Database upgrade kit: the plain-language change list and the manual SQL
; fallback. The upgrade tool itself is hub-db-upgrade.exe (bundled above with
; the rest of the app), so the customer needs no Python and no terminal.
Source: "DATABASE-UPGRADE.md";                      DestDir: "{app}\Database Changes"; DestName: "README.md"; Flags: ignoreversion
Source: "..\database-changes\CLIENT_DATABASE_CHANGES.md"; DestDir: "{app}\Database Changes"; Flags: ignoreversion
Source: "..\database-changes\manual_changes.sql";         DestDir: "{app}\Database Changes"; Flags: ignoreversion

[Dirs]
; Writable data directory outside Program Files. The launcher writes hub.env,
; SQLite queues, and logs here so a LocalSystem service can open them without
; UAC virtualisation.
Name: "{commonappdata}\{#HubName}";       Permissions: users-modify
Name: "{commonappdata}\{#HubName}\logs";  Permissions: users-modify

; Empty loose-content directory. The Hub reads update modules' patched
; assets from here (via HUB_RESOURCES_DIR below) so a content module can
; add/replace resources without shipping a new exe.
Name: "{app}\resources"

[InstallDelete]
; A full install ships every template, stylesheet and web bundle itself, so any
; loose overlay left in {app}\resources by an earlier update module would shadow
; the new files and make the UI look like an old version. Clear it, and drop web
; bundles from previous builds. Update modules re-apply on top later.
Type: filesandordirs; Name: "{app}\resources\templates"
Type: filesandordirs; Name: "{app}\resources\static"
Type: files;          Name: "{app}\resources\*.json"
Type: filesandordirs; Name: "{app}\webroot\_expo"

[Registry]
; Point the Hub at its loose webroot/resources so content modules can patch
; them without a new exe. HKLM environment is read by the LocalSystem service.
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; \
    ValueType: string; ValueName: "WEBROOT_DIR"; ValueData: "{app}\webroot"; \
    Flags: preservestringtype
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; \
    ValueType: string; ValueName: "HUB_RESOURCES_DIR"; ValueData: "{app}\resources"; \
    Flags: preservestringtype

; Associate .hubpkg so double-clicking an update module runs the updater.
Root: HKCR; Subkey: ".hubpkg"; ValueType: string; ValueName: ""; ValueData: "ChicagoBiFold.HubUpdate"; Flags: uninsdeletekey
Root: HKCR; Subkey: "ChicagoBiFold.HubUpdate"; ValueType: string; ValueName: ""; ValueData: "Chicago BiFold Hub Update Module"; Flags: uninsdeletekey
Root: HKCR; Subkey: "ChicagoBiFold.HubUpdate\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#HubUpdateExe}"" ""%1"""; Flags: uninsdeletekey

[Icons]
Name: "{group}\Open Dashboard";      Filename: "http://localhost:{#HubPort}/dashboard"; IconFilename: "{app}\hub.ico"
Name: "{group}\Re-run setup";        Filename: "{app}\{#HubWizardExe}"; Parameters: """{commonappdata}\{#HubName}"""
Name: "{group}\Access Hub folder";   Filename: "{app}"
Name: "{group}\Apply update module"; Filename: "{app}\{#HubUpdateExe}"
Name: "{group}\Upgrade Access database"; Filename: "{app}\{#HubDbUpgradeExe}"
Name: "{group}\Database upgrade notes"; Filename: "{app}\Database Changes"
Name: "{group}\Install guide"; Filename: "{app}\README.md"
Name: "{group}\Uninstall Access Hub"; Filename: "{uninstallexe}"
Name: "{commondesktop}\Access Hub Dashboard"; Filename: "http://localhost:{#HubPort}/dashboard"; IconFilename: "{app}\hub.ico"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Put a shortcut to the dashboard on the desktop"; GroupDescription: "Additional shortcuts:"

[Run]
#if HaveAce
; 0. Access ODBC driver — installed silently and ONLY when it is genuinely
;    missing (Check: NeedAccessDriverInstall). This is deliberate and important:
;    the Access Database Engine corrupts itself if it is installed a second
;    time on top of an existing copy, so we NEVER re-run it when a compatible
;    driver is already registered. Combined with bundling (no download, so
;    nothing to intercept or half-download) and never asking the customer to
;    install it by hand, this makes the driver step single-path and hands-off.
;    /quiet = no window for the customer to touch; /norestart keeps the
;    installer in control of any reboot.
Filename: "{tmp}\AccessDatabaseEngine_X64.exe"; \
    Parameters: "/quiet /norestart"; \
    StatusMsg: "Installing the Access database driver..."; \
    Flags: waituntilterminated; \
    Check: NeedAccessDriverInstall
#endif

; 1. Register the Windows service with nssm. InitializeSetup has already
;    stopped and DELETED any pre-existing service, so this always creates a
;    clean one. The data directory is pinned via the HUB_DATA_DIR environment
;    variable below (NOT a --config-dir argument): the ProgramData path
;    contains spaces, and a quoted argument does not survive Inno -> nssm ->
;    argparse intact, whereas an environment value does.
Filename: "{app}\nssm.exe"; \
    Parameters: "install {#HubServiceName} ""{app}\{#HubExe}"""; \
    Flags: runhidden waituntilterminated

Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} AppDirectory ""{app}"""; \
    Flags: runhidden waituntilterminated

Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} DisplayName ""{#HubName}"""; \
    Flags: runhidden waituntilterminated

Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} Description ""Chicago BiFold shop-floor transaction queue and Access sync gateway."""; \
    Flags: runhidden waituntilterminated

Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} Start SERVICE_AUTO_START"; \
    Flags: runhidden waituntilterminated

; Stdout/stderr go to files under ProgramData so IT can pull them without
; touching Program Files. NSSM rotates them at a hard byte cap.
Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} AppStdout ""{commonappdata}\{#HubName}\logs\service-stdout.log"""; \
    Flags: runhidden waituntilterminated

Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} AppStderr ""{commonappdata}\{#HubName}\logs\service-stderr.log"""; \
    Flags: runhidden waituntilterminated

Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} AppRotateFiles 1"; \
    Flags: runhidden waituntilterminated

Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} AppRotateBytes 10485760"; \
    Flags: runhidden waituntilterminated

; Also set WEBROOT_DIR/HUB_RESOURCES_DIR directly on the service via nssm so
; they take effect without a reboot (the [Registry] entries above set the
; same values in the machine environment for any other process that reads
; them, but nssm-managed services do not re-read HKLM env without this).
Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} AppEnvironmentExtra ""HUB_DATA_DIR={commonappdata}\{#HubName}"" ""WEBROOT_DIR={app}\webroot"" ""HUB_RESOURCES_DIR={app}\resources"""; \
    Flags: runhidden waituntilterminated

; 3. Firewall: TCP 8000 in for LAN devices. Ok if the rule already exists --
;    netsh will just add another with the same name, which we accept because
;    the uninstaller wipes them all by name.
Filename: "netsh"; \
    Parameters: "advfirewall firewall add rule name=""Chicago BiFold Access Hub"" dir=in action=allow protocol=TCP localport={#HubPort} profile=any"; \
    Flags: runhidden waituntilterminated

; 4. First-run wizard: interactive, blocking. Runs AFTER the service is
;    registered (so the wizard can set the service account for a network-share
;    database via nssm ObjectName) and BEFORE it starts (so hub.env exists when
;    the service boots). Runs as the installing user so its file picker can see
;    the user's mapped drives.
Filename: "{app}\{#HubWizardExe}"; \
    Parameters: """{commonappdata}\{#HubName}"""; \
    StatusMsg: "Configuring the Hub for this machine..."; \
    Flags: waituntilterminated

; 5. Start the service.
Filename: "{app}\nssm.exe"; \
    Parameters: "start {#HubServiceName}"; \
    Flags: runhidden waituntilterminated

; 5b. Post-start verification: polls the service's own /health and warns ONLY
;     if the Hub is not responding or cannot open the Access database. A
;     healthy install shows nothing. This surfaces a network-share / account
;     problem on-screen at install time instead of leaving it to be discovered
;     from the dashboard later.
Filename: "{app}\{#HubWizardExe}"; \
    Parameters: "--verify"; \
    StatusMsg: "Verifying the Hub is running and can reach the database..."; \
    Flags: waituntilterminated

; 6. Post-install: open the dashboard so the customer sees it come up.
Filename: "http://localhost:{#HubPort}/dashboard"; \
    Flags: shellexec postinstall skipifsilent nowait; \
    Description: "Open the dashboard now"

[UninstallRun]
; Reverse order of the [Run] section. Fail-silent because a partial install
; that never registered the service should not stop the uninstaller from
; removing the files.
Filename: "{app}\nssm.exe"; Parameters: "stop {#HubServiceName}"; Flags: runhidden waituntilterminated; RunOnceId: "StopHubService"
Filename: "{app}\nssm.exe"; Parameters: "remove {#HubServiceName} confirm"; Flags: runhidden waituntilterminated; RunOnceId: "RemoveHubService"
Filename: "netsh"; Parameters: "advfirewall firewall delete rule name=""Chicago BiFold Access Hub"" protocol=TCP localport={#HubPort}"; Flags: runhidden waituntilterminated; RunOnceId: "RemoveHubFirewall"

[UninstallDelete]
; ProgramData is deliberately NOT deleted. It carries the SQLite queue and
; logs; a reinstall on the same PC then does not start from a blank slate.
; The uninstaller says so on-screen (see [Messages] below).

[Messages]
; WelcomeLabel2 is the body text on the installer's first page. (Inno has no
; "BeforeInstall" message; using it silently dropped this explanation.)
#if HaveAce
WelcomeLabel2=This installer does everything for you:%n%n  1. Install the Access database driver%n  2. Copy the Hub to Program Files%n  3. Ask where DBMS_be.accdb lives, set an admin password, and offer the one-time database upgrade (with automatic backup)%n  4. Register a Windows service and open TCP {#HubPort} on the LAN%n  5. Start the Hub and open the dashboard%n%nYou do not need to install anything else by hand. Just click Next.
#else
WelcomeLabel2=This installer will:%n%n  1. Copy the Hub to Program Files%n  2. Ask where DBMS_be.accdb lives and set an admin password%n  3. Register a Windows service and open TCP {#HubPort} on the LAN%n  4. Start the Hub and open the dashboard%n%nIt does NOT install Python. If the Access ODBC driver is missing, the setup wizard links you to Microsoft's download.
#endif
FinishedLabel=Setup finished. The Hub is running as the "{#HubName}" Windows service and reachable at http://<this-pc>:{#HubPort}/dashboard.
UninstalledAll={#HubName} was uninstalled.%n%nYour queue database and logs under %ProgramData%\{#HubName} were kept in case you reinstall. Delete that folder by hand if you no longer need them.

[Code]
{
  Stop AND remove any pre-existing service before we install ours.

  Two reasons:
    1. A running service holds a lock on access-hub.exe, so the file copy
       would fail with a confusing "file in use" error.
    2. `nssm install` refuses to register a service name that already exists.
       If a leftover ChicagoAccessHub service is present (e.g. from an older
       deployment), our install would silently keep the OLD registration --
       pointing at a stale/deleted path -- and the service would never start.
       So we delete it here and let [Run] create a clean one.
}
function InitializeSetup(): Boolean;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\sc.exe'), 'stop {#HubServiceName}', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\sc.exe'), 'delete {#HubServiceName}', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := True;
end;

{
  True when a Microsoft Access ODBC driver is ALREADY registered on this PC.

  The Access Database Engine registers "Microsoft Access Driver (*.mdb,
  *.accdb)" under ODBCINST.INI. We check both the 64-bit view and the 32-bit
  (WOW6432Node) view, so a pre-existing engine of EITHER bitness counts. This
  is what stops the double-install: the bundled engine is only ever run when
  this returns False, because re-installing the engine on top of an existing
  copy is exactly what corrupts it.
}
function AccessOdbcDriverInstalled(): Boolean;
begin
  Result :=
    RegKeyExists(HKLM, 'SOFTWARE\ODBC\ODBCINST.INI\Microsoft Access Driver (*.mdb, *.accdb)') or
    RegKeyExists(HKLM, 'SOFTWARE\WOW6432Node\ODBC\ODBCINST.INI\Microsoft Access Driver (*.mdb, *.accdb)');
end;

{ Check function for the bundled-driver [Run] entry: install only if missing. }
function NeedAccessDriverInstall(): Boolean;
begin
  Result := not AccessOdbcDriverInstalled();
end;

{ ── Preflight readiness check ─────────────────────────────────────────────
  An industrial "is this PC ready?" page shown BEFORE anything is installed.
  Every requirement is reported as [ OK ] / [WARN] / [FAIL], and Setup refuses
  to continue while any [FAIL] remains -- so a problem is visible on screen up
  front instead of surfacing half-way through the install in front of a client. }
var
  PreflightPage: TWizardPage;
  PreflightMemo: TNewMemo;

function HubServiceExists(): Boolean;
begin
  Result := RegKeyExists(HKLM, 'SYSTEM\CurrentControlSet\Services\{#HubServiceName}');
end;

function BuildPreflightReport(var FatalCount: Integer): String;
var
  s: String;
  ver: TWindowsVersion;
begin
  FatalCount := 0;
  GetWindowsVersionEx(ver);
  s := '';

  if IsWin64 then
    s := s + '[ OK ]   64-bit Windows' + #13#10
  else begin
    s := s + '[FAIL]   Not 64-bit Windows (required)' + #13#10;
    FatalCount := FatalCount + 1;
  end;

  if ver.Major >= 10 then
    s := s + '[ OK ]   Windows ' + IntToStr(ver.Major) + '.' + IntToStr(ver.Minor) +
             ' (build ' + IntToStr(ver.Build) + ')' + #13#10
  else begin
    s := s + '[FAIL]   Windows 10 or newer required' + #13#10;
    FatalCount := FatalCount + 1;
  end;

  if IsAdminInstallMode then
    s := s + '[ OK ]   Administrator rights' + #13#10
  else begin
    s := s + '[FAIL]   Administrator rights required' + #13#10;
    FatalCount := FatalCount + 1;
  end;

  if AccessOdbcDriverInstalled() then
    s := s + '[ OK ]   Microsoft Access ODBC driver is installed' + #13#10
  else begin
#if HaveAce
    s := s + '[ OK ]   Access ODBC driver will be installed (bundled)' + #13#10;
#else
    s := s + '[FAIL]   Access ODBC driver is MISSING and not bundled in this installer' + #13#10;
    FatalCount := FatalCount + 1;
#endif
  end;

  if HubServiceExists() then
    s := s + '[WARN]   An existing Hub service was found -- it will be replaced' + #13#10
  else
    s := s + '[ OK ]   No conflicting Hub service' + #13#10;

  Result := s;
end;

procedure InitializeWizard();
begin
  PreflightPage := CreateCustomPage(wpWelcome,
    'System readiness check',
    'Setup checked this PC before installing anything.');
  PreflightMemo := TNewMemo.Create(PreflightPage);
  PreflightMemo.Parent := PreflightPage.Surface;
  PreflightMemo.SetBounds(0, 0, PreflightPage.SurfaceWidth, PreflightPage.SurfaceHeight);
  PreflightMemo.ReadOnly := True;
  PreflightMemo.ScrollBars := ssVertical;
  PreflightMemo.Font.Name := 'Consolas';
end;

procedure CurPageChanged(CurPageID: Integer);
var
  report: String;
  fatal: Integer;
begin
  if CurPageID = PreflightPage.ID then begin
    report := BuildPreflightReport(fatal);
    if fatal > 0 then
      report := report + #13#10 + '>>> ' + IntToStr(fatal) +
                ' problem(s) must be fixed before installing.'
    else
      report := report + #13#10 + 'All checks passed. Click Next to install.';
    PreflightMemo.Lines.Text := report;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  fatal: Integer;
begin
  Result := True;
  if CurPageID = PreflightPage.ID then begin
    BuildPreflightReport(fatal);
    if fatal > 0 then begin
      MsgBox('This PC is not ready to install the Hub.' + #13#10#13#10 +
             'Fix the items marked [FAIL] on the readiness page, then run Setup again.',
             mbError, MB_OK);
      Result := False;
    end;
  end;
end;
