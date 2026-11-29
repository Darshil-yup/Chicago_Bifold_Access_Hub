"""
Show the Hub's contact documents inside the Access front end.

The Hub keeps a contact's documents in T_ContactDocAttachments (files under the T_Directory 'Contact Doc Attachements' folder). The
Access Contacts form (F_Contact_Details) only shows its own attachment field, so those files never appear there. This tool edits a
FRONT-END file (DBMS.accdb, the one with the forms, not DBMS_be.accdb) so the form also lists them. Each step is skipped when it is
already done, so it is safe to run twice:

  1. links T_ContactDocAttachments into the front end (same back end the other tables use);
  2. creates the form F_ContactDocs_Sub: a read-only list, file name (click to open the file), date added;
  3. puts that list on F_Contact_Details beside the native Documents box (the native box is made narrower, not removed);
  4. renames the native attachment control TXB_Documents to Documents, which the 'Manage Documents' button's macro looks for
     (without this the button says "There is no field named 'Documents' in the current record").

  python add_contact_documents_to_access.py --fe "C:\\path\\DBMS.accdb"            (makes DBMS.backup-<time>-docslist.accdb first)

Close Access on that file first (every PC if it is shared). Needs Microsoft Access and the pywin32 package. Nothing in the back end or
in any contact is changed. Needs T_ContactDocAttachments to exist in the back end (run the Database Changes tool first).
Exit code 0 on success, 1 when it could not run.
"""
from __future__ import annotations

import argparse
import datetime as dt
import shutil
import sys
from pathlib import Path

MAIN_FORM = "F_Contact_Details"
SUB_FORM = "F_ContactDocs_Sub"
SUB_CONTROL = "sfContactDocs"
TABLE = "T_ContactDocAttachments"

AC_FORM, AC_DESIGN, AC_SUBFORM, AC_TEXTBOX = 2, 1, 112, 109
AC_SAVE_YES = 1
AC_LINK, AC_TABLE = 2, 0


def _has(collection, name: str) -> bool:
    return any(o.Name == name for o in collection)


def _backend_path(db) -> str:
    for t in db.TableDefs:
        if t.Name == "T_Contacts" and t.Connect:
            return t.Connect.split("DATABASE=", 1)[1].split(";")[0]
    raise RuntimeError("T_Contacts is not a linked table in this file; this does not look like the front end.")


def apply(fe: str, log=print) -> int:
    import win32com.client as w
    app = w.DispatchEx("Access.Application")            # always a NEW instance: never attach to a window the user has open
    try:
        app.AutomationSecurity = 3
    except Exception:  # noqa: BLE001
        pass
    app.OpenCurrentDatabase(fe)
    try:
        db = app.CurrentDb()
        if not _has(app.CurrentProject.AllForms, MAIN_FORM):
            log(f"{MAIN_FORM} not found: this is not the front end.")
            return 1

        # 1. link the table
        if _has(db.TableDefs, TABLE):
            log("1. table already linked")
        else:
            be = _backend_path(db)
            app.DoCmd.TransferDatabase(AC_LINK, "Microsoft Access", be, AC_TABLE, TABLE, TABLE)
            log(f"1. linked {TABLE} from {be}")
            db = app.CurrentDb()
            if not _has(db.TableDefs, TABLE):
                log("   the link did not appear: does the back end have the table? Run the Database Changes tool first.")
                return 1

        # 2. the list form
        if _has(app.CurrentProject.AllForms, SUB_FORM):
            log("2. list form already exists")
        else:
            f = app.CreateForm()
            tmp = f.Name
            f.RecordSource = f"SELECT ID, Contact_ID, FileName, FilePath, DateAdded, AddedBy FROM {TABLE} ORDER BY ID DESC"
            f.DefaultView = 1                           # continuous
            f.RecordSelectors = False
            f.NavigationButtons = False
            f.AllowAdditions = False
            f.AllowDeletions = False
            f.AllowEdits = False
            f.DividingLines = True
            f.ScrollBars = 2
            f.Section(0).Height = 300
            name = app.CreateControl(tmp, AC_TEXTBOX, 0, "", "", 0, 0, 2000, 285)
            name.Name = "txtFile"
            name.ControlSource = '=[FileName] & "#" & [FilePath] & "#"'
            name.IsHyperlink = True
            name.Locked = True
            name.ControlTipText = "Click to open the file"
            when = app.CreateControl(tmp, AC_TEXTBOX, 0, "", "", 2040, 0, 960, 285)
            when.Name = "txtAdded"
            when.ControlSource = "DateAdded"
            when.Format = "dd-mmm-yy"
            when.Locked = True
            for ctl in (name, when):
                ctl.BorderStyle = 0
                ctl.FontSize = 9
            app.DoCmd.Close(AC_FORM, tmp, AC_SAVE_YES)
            app.DoCmd.Rename(SUB_FORM, AC_FORM, tmp)
            log(f"2. created form {SUB_FORM}")

        # 3 + 4. the main form
        app.DoCmd.OpenForm(MAIN_FORM, AC_DESIGN)
        main = app.Forms(MAIN_FORM)
        names = [c.Name for c in main.Controls]
        if SUB_CONTROL in names:
            log("3. list already on the contact form")
        else:
            nat = main.Controls("TXB_Documents") if "TXB_Documents" in names else main.Controls("Documents")
            left, top, width, height = nat.Left, nat.Top, nat.Width, nat.Height
            nat.Width = 1700
            sub = app.CreateControl(MAIN_FORM, AC_SUBFORM, 0, "", "", left + 1760, top, width - 1760, height)
            sub.Name = SUB_CONTROL
            sub.SourceObject = SUB_FORM
            sub.LinkMasterFields = "ID"
            sub.LinkChildFields = "Contact_ID"
            log("3. added the list beside the Documents box")
        names = [c.Name for c in main.Controls]
        if "TXB_Documents" in names and "Documents" not in names:
            main.Controls("TXB_Documents").Name = "Documents"
            log("4. renamed the attachment control to Documents (Manage Documents button now finds it)")
        else:
            log("4. attachment control name already right")
        app.DoCmd.Close(AC_FORM, MAIN_FORM, AC_SAVE_YES)
        return 0
    finally:
        try:
            app.CloseCurrentDatabase()
        finally:
            app.Quit()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--fe", required=True, help="the front-end .accdb (the one with the forms)")
    ap.add_argument("--no-backup", action="store_true")
    a = ap.parse_args(argv)
    src = Path(a.fe)
    if not src.is_file():
        print(f"File not found: {src}")
        return 1
    if not a.no_backup:
        backup = src.with_name(f"{src.stem}.backup-{dt.datetime.now():%Y%m%d-%H%M%S}-docslist{src.suffix}")
        shutil.copy2(src, backup)
        print(f"Backup: {backup}")
    try:
        return apply(str(src))
    except Exception as e:  # noqa: BLE001
        print(f"Could not finish: {e}\nRestore the backup file if the form looks wrong.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
