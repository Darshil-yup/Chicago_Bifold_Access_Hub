r"""
Release preflight: one report that says whether the module is ready to send to the client.

  python deploy\release_preflight.py                       everything (about 15-25 minutes: the test suites and the frozen-exe smoke test dominate)
  python deploy\release_preflight.py --quick               skip the test suites and the smoke test (about 1 minute)
  python deploy\release_preflight.py --version 1.6.25      the module to check (default: the newest dist\modules\AccessHub-Update-*.hubpkg)

READ-ONLY. It never writes to a real Access database, to the installed Hub's data, or to the delivery folder; it opens Access with
ReadOnly=1 and SQLite with mode=ro, prints only the NAMES of hub.env keys (never values), and writes one file: dist\RELEASE-READINESS-<version>.md.
The suites run one after another (they share test databases; running them together corrupts them). The smoke test runs the built
exe in a throw-away sandbox (.claude\pkg_<version>_smoke.py).

Sections: A package and delivery folder  B documents  C live Access database  D installed Hub  E Hub database against Access
          F fresh-install seed  G Manager exe  H source test suites  I frozen-exe smoke test
Result per item: PASS, WARN (look at it, does not block), FAIL (fix before sending), SKIP. Exit code 1 when anything FAILs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DIST = REPO / "dist"
PROGDATA = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Chicago BiFold Access Hub"
PROGFILES = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Chicago BiFold Access Hub"
PY = REPO / ".venv" / "Scripts" / "python.exe"
if not PY.exists():
    PY = Path(sys.executable)

rows: list = []
section = ""


def sec(name: str) -> None:
    global section
    section = name
    print(f"\n== {name}", flush=True)


def add(status: str, name: str, detail: str = "") -> None:
    rows.append((section, status, name, detail))
    print(f"{status:5} {name}" + (f"   [{detail}]" if detail else ""), flush=True)


def check(ok, name: str, detail: str = "", warn: bool = False) -> bool:
    add("PASS" if ok else ("WARN" if warn else "FAIL"), name, detail)
    return bool(ok)


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ro_sqlite(p: Path) -> sqlite3.Connection:
    return sqlite3.connect("file:" + p.as_posix() + "?mode=ro", uri=True)


def run(cmd, cwd=None, timeout=1800):
    t = time.time()
    p = subprocess.run(cmd, cwd=str(cwd or REPO), capture_output=True, text=True, timeout=timeout, errors="replace")
    return p.returncode, (p.stdout or "") + (p.stderr or ""), time.time() - t


def newest_package() -> Path | None:
    pk = sorted((DIST / "modules").glob("AccessHub-Update-*.hubpkg"), key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.stem)))
    return pk[-1] if pk else None


def is_test(name: str) -> bool:
    n = (name or "").strip().lower()
    return n in ("alpha", "bravo") or n.startswith(("preview", "zz test", "zz "))


def env_value(key: str) -> str:
    try:
        for line in (PROGDATA / "hub.env").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


# ---------------------------------------------------------------------------------------------------------- A package + delivery
def section_package(ver: str):
    sec("A. Package and delivery folder")
    pkg = DIST / "modules" / f"AccessHub-Update-{ver}.hubpkg"
    folder = DIST / f"AccessHub-Update-v{ver}"
    zp = DIST / f"AccessHub-Update-v{ver}.zip"
    if not check(pkg.is_file(), f"package exists ({pkg.name})", f"{pkg.stat().st_size:,} bytes" if pkg.is_file() else "missing"):
        return
    side = pkg.with_suffix(".sha256")
    want = side.read_text().split()[0].lower() if side.is_file() and side.read_text().split() else ""
    check(want and sha(pkg) == want, "package sha256 equals its .sha256 file", sha(pkg)[:16])
    try:
        z = zipfile.ZipFile(pkg)
        check(z.testzip() is None, "package archive is intact")
        man = json.loads(z.read("manifest.json").decode("utf-8-sig"))
        check(man.get("version") == ver, "manifest version", str(man.get("version")))
        check(man.get("min_version") == "1.5.0", "manifest min_version is 1.5.0", str(man.get("min_version")))
        names = z.namelist()
        check(any(n.endswith("payload/access-hub.exe") for n in names), "payload contains access-hub.exe")
        for comp in man.get("components", []):
            if comp.get("target") == "access-hub.exe":
                check(hashlib.sha256(z.read("payload/access-hub.exe")).hexdigest() == comp["sha256"], "exe sha256 matches the manifest")
        bad = [n for n in names if re.search(r"import_contact_documents|add_contact_documents_to_access|backfill_clocking_to_access|\.accdb|timesheet\.db", n, re.I)]
        check(not bad, "package holds no tools, databases or client data", ", ".join(bad[:3]))
        pairs = [("templates/dashboard.html", REPO / "access-hub/templates/dashboard.html"),
                 ("templates/timesheet.html", REPO / "Timesheet/templates/timesheet.html"),
                 ("templates/unified_login.html", REPO / "access-hub/templates/unified_login.html"),
                 ("templates/_hubnav.html", REPO / "access-hub/templates/_hubnav.html"),
                 ("static/hub.css", REPO / "access-hub/static/hub.css")]
        for rel, src in pairs:
            member = next((n for n in names if n.replace("\\", "/").endswith("payload/resources/" + rel)), None)
            if member and src.is_file():
                a = z.read(member).replace(b"\r\n", b"\n")
                b = src.read_bytes().replace(b"\r\n", b"\n")
                check(a == b, f"payload {rel} equals the source")
            else:
                add("WARN", f"payload {rel}", "not found to compare")
        markers = {"templates/dashboard.html": ["ct-doc-name", "#detail-clock .tablewrap", "Export"],
                   "templates/timesheet.html": ["punch_exists", "confirm_overwrite"],
                   "templates/unified_login.html": ["punch_exists"]}
        for rel, ms in markers.items():
            member = next((n for n in names if n.replace("\\", "/").endswith("payload/resources/" + rel)), None)
            text = z.read(member).decode("utf-8", "replace") if member else ""
            miss = [m for m in ms if m not in text]
            check(member and not miss, f"{rel} carries the latest features", "missing: " + ", ".join(miss) if miss else "")
    except Exception as e:  # noqa: BLE001
        check(False, "package could be read", str(e))
    if not check(folder.is_dir(), "delivery folder exists", folder.name):
        return
    dp = folder / pkg.name
    check(dp.is_file() and sha(dp) == sha(pkg), "delivery folder holds the same package, byte for byte")
    check((folder / pkg.with_suffix(".sha256").name).is_file(), "delivery folder holds the .sha256")
    others = [p.name for p in folder.glob("*.hubpkg") if p.name != pkg.name]
    check(not others, "no other .hubpkg in the delivery folder", ", ".join(others))
    stray = [str(p.relative_to(folder)) for p in folder.rglob("*") if "__pycache__" in p.parts or p.suffix == ".pyc" or p.name.startswith("upgrade-report")]
    check(not stray, "no bytecode or old upgrade reports in the delivery folder (they would ship to the client)", "; ".join(stray[:3]))
    must = ["Apply-Update.bat", "README-UPDATE.md", "GO-LIVE-CHECKLIST.md", "AccessHub-Manager.exe", "AccessHub-Manager-CHECKLIST.md",
            "Set-FollowupKeys.bat", "Database Changes/upgrade_database.bat", "Database Changes/upgrade_database.py",
            "Database Changes/README.md", "Contact Documents Tools/README.md", "Contact Documents Tools/contact_documents.py",
            "Contact Documents Tools/import_contact_documents.py", "Contact Documents Tools/add_contact_documents_to_access.py",
            "Contact Documents Tools/backfill_clocking_to_access.py"]
    miss = [m for m in must if not (folder / m).exists()]
    check(not miss, "delivery folder has every required file", ", ".join(miss))
    bat = folder / "Apply-Update.bat"
    if bat.is_file():
        t = bat.read_text(errors="replace")
        check("STAGE" in t and "PUBLIC" in t, "Apply-Update.bat copies to a local folder first (mapped-drive fix)")
    check(not (DIST / "modules" / "Apply-Update.bat").exists(), "no stale Apply-Update.bat in dist\\modules (it applies the wrong package)")
    for tool in ("import_contact_documents", "add_contact_documents_to_access", "backfill_clocking_to_access"):
        p = folder / "Contact Documents Tools" / f"{tool}.py"
        if p.is_file():
            rc, out, _ = run([str(PY), "-B", "-I", str(p), "--help"], cwd=p.parent, timeout=60)
            check(rc == 0 and "usage" in out.lower(), f"{tool}.py starts (--help) from the delivery folder")
    if zp.is_file():
        z2 = zipfile.ZipFile(zp)
        check(z2.testzip() is None, "delivery zip is intact", f"{zp.stat().st_size:,} bytes")
        top = f"AccessHub-Update-v{ver}/"
        zn = sorted(n[len(top):] for n in z2.namelist() if n.startswith(top) and not n.endswith("/"))
        fn = sorted(str(p.relative_to(folder)).replace("\\", "/") for p in folder.rglob("*") if p.is_file())
        check(zn == fn, "zip file list equals the delivery folder", f"{len(zn)} files" if zn == fn else f"zip {len(zn)} vs folder {len(fn)}")
        zs = zp.with_suffix(".zip.sha256")
        ok = zs.is_file() and zs.read_text().split() and zs.read_text().split()[0].lower() == sha(zp)
        check(ok, "zip sha256 equals its .sha256 file", sha(zp)[:16])
        newer = [p.name for p in folder.rglob("*") if p.is_file() and p.stat().st_mtime > zp.stat().st_mtime + 2]
        check(not newer, "zip is newer than every file in the folder (nothing edited after zipping)", ", ".join(newer[:3]))
    else:
        add("FAIL", "delivery zip exists", zp.name)


# ---------------------------------------------------------------------------------------------------------- B documents
def section_docs(ver: str):
    sec("B. Documents and version consistency")
    folder = DIST / f"AccessHub-Update-v{ver}"
    cl = (REPO / "CHANGELOG.md").read_text(encoding="utf-8", errors="replace") if (REPO / "CHANGELOG.md").is_file() else ""
    check(ver in cl[:4000], "CHANGELOG mentions this version near the top")
    check((DIST / "modules" / f"RELEASE-NOTES-{ver}.md").is_file(), "release notes exist")
    ru = folder / "README-UPDATE.md"
    t = ru.read_text(encoding="utf-8", errors="replace") if ru.is_file() else ""
    check(f"v{ver}" in t[:400], "README-UPDATE.md is for this version")
    for phrase in ("Contact Documents Tools", "T_ContactDocAttachments", "Export", "IIF", "clock-in", "scrolls in its own box"):
        check(phrase.lower() in t.lower(), f"README-UPDATE.md covers '{phrase}'", warn=True)
    check("older clock history" in t.lower(), "README-UPDATE.md points to the clock back-fill", warn=True)
    hits = {}
    pat = re.compile(r"darshil|darsh\b|C:\\Users\\darsh|D:\\project|D:\\HubDev|FOLLOWUP_SECRET\s*=\s*\S|gmail\.com", re.I)
    for p in folder.rglob("*"):
        if p.is_file() and p.suffix.lower() in (".md", ".txt", ".bat", ".py", ".ps1", ".sql", ".json", ".csv"):
            try:
                n = len(pat.findall(p.read_text(encoding="utf-8", errors="ignore")))
            except OSError:
                n = 0
            if n:
                hits[str(p.relative_to(folder))] = n
    check(not hits, "no developer paths, e-mails or secrets in the delivery text files", "; ".join(f"{k} x{v}" for k, v in hits.items()), warn=True)


# ---------------------------------------------------------------------------------------------------------- C live Access
def section_access(db: Path):
    sec("C. Live Access database (read-only)")
    if not check(db.is_file(), "back-end database found", str(db)):
        return None
    import pyodbc
    check(not list(db.parent.glob(db.stem + ".laccdb")), "nobody has the database open right now", warn=True)
    size = db.stat().st_size
    check(size < 1_500_000_000, "database well under the 2 GB Access limit", f"{size/1e6:.0f} MB", warn=True)
    try:
        import shutil
        free = shutil.disk_usage(str(db.parent)).free
        check(free > 3_000_000_000, "free space next to the database for backups", f"{free/1e9:.1f} GB", warn=True)
    except OSError:
        pass
    try:
        c = pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={db};ReadOnly=1;")
    except Exception as e:  # noqa: BLE001
        check(False, "database opens read-only", str(e)[:120])
        return None
    cur = c.cursor()
    tables = {r.table_name for r in cur.tables(tableType="TABLE")}
    need = ["T_Contacts", "T_ContactType", "T_ContactDocAttachments", "T_EmployeeClocking", "T_TimeSheetClocking", "T_TimeSheetList",
            "T_TimeSheetDetails", "T_Directory", "T_Inquiry", "T_Parts", "T_Zip", "T_Timesheet_Weeks", "T_Timeoff_logs",
            "T_Email_Outbox", "T_Email_Settings"]
    miss = [t for t in need if t not in tables]
    check(not miss, "every table the Hub needs exists", "missing: " + ", ".join(miss))

    def cols(t):
        return {r.column_name for r in cur.columns(table=t)}
    for t, cs in {"T_Inquiry": ["Recipient_Email", "Duplicate_Of"], "T_Contacts": ["Joining Date", "Probation Days", "ProfilePicture", "Documents"],
                  "T_TimeSheetClocking": ["Employee_ID", "Dt_Date", "Clock_In", "Clock_Out", "Lunch", "Duration"],
                  "T_EmployeeClocking": ["Employee_ID", "Clock_Date", "Clock-In", "Clock-Out", "Time_Worked"],
                  "T_ContactDocAttachments": ["Contact_ID", "FileName", "FilePath", "DateAdded", "AddedBy"]}.items():
        if t in tables:
            m = [x for x in cs if x not in cols(t)]
            check(not m, f"{t} has the columns the Hub uses", "missing: " + ", ".join(m))
    if "T_Directory" in tables:
        row = cur.execute("SELECT [Path] FROM T_Directory WHERE Purpose = 'Contact Doc Attachements'").fetchone()
        base = Path((row[0] or "").strip()) if row and row[0] else None
        check(base is not None, "T_Directory names the contact documents folder", str(base))
        if base:
            check(base.is_dir(), "the contact documents folder exists", str(base), warn=True)
            if base.is_dir():
                check(os.access(base, os.W_OK), "the folder is writable by this account", warn=True)
            if "T_ContactDocAttachments" in tables:
                docs = cur.execute("SELECT ID, Contact_ID, FilePath FROM T_ContactDocAttachments").fetchall()
                missing = [d for d in docs if d[2] and not Path(d[2]).exists()]
                check(not missing, f"all {len(docs)} registered documents exist on disk", f"{len(missing)} missing" if missing else "")
                ids = {r[0] for r in cur.execute("SELECT ID FROM T_Contacts")}
                orphans = [d for d in docs if d[1] not in ids]
                check(not orphans, "every document belongs to an existing contact", f"{len(orphans)} orphan rows" if orphans else "")
                outside = [d for d in docs if d[2] and base.is_dir() and base.as_posix().lower() not in Path(d[2]).as_posix().lower()]
                check(not outside, "every document path is under the documents folder", f"{len(outside)} outside" if outside else "", warn=True)
    if "T_EmployeeClocking" in tables:
        emp = cur.execute("SELECT Employee_ID, Clock_Date, [Clock-In], [Clock-Out], Time_Worked, ID FROM T_EmployeeClocking").fetchall()
        cid = {r[0] for r in cur.execute("SELECT ID FROM T_Contacts")}
        groups: dict = {}
        for r in emp:
            if r[1] is not None:
                groups.setdefault((r[0], r[1].date()), []).append(r[5])
        dupids = sorted(i for v in groups.values() if len(v) > 1 for i in v)
        dup = sum(1 for v in groups.values() if len(v) > 1)
        unk_ids = sorted(r[5] for r in emp if r[0] not in cid)
        neg = sum(1 for r in emp if r[4] is not None and r[4] < 0)
        big = sum(1 for r in emp if r[4] is not None and r[4] > 1)
        noemp = len(unk_ids)
        check(dup == 0, f"T_EmployeeClocking: one row per employee and day ({len(emp)} rows)", f"{dup} days with 2+ rows, row IDs {dupids[:20]} (the client's own early rows from 2023 are the usual cause)" if dup else "", warn=True)
        check(noemp == 0, "T_EmployeeClocking: every Employee_ID is a contact", f"{noemp} rows, IDs {unk_ids[:20]} (blank or unknown employee)" if noemp else "", warn=True)
        check(neg == 0 and big == 0, "T_EmployeeClocking: no negative or over-24-hour rows", f"{neg} negative, {big} over 24 h", warn=True)
        span = [r[1] for r in emp if r[1]]
        add("PASS", "T_EmployeeClocking date range", f"{min(span):%Y-%m-%d} to {max(span):%Y-%m-%d}" if span else "empty")
    c.close()
    return db


# ---------------------------------------------------------------------------------------------------------- D installed Hub
def section_hub(ver: str):
    sec("D. Installed Hub on this PC (read-only)")
    vf = PROGFILES / "VERSION"
    v = vf.read_text().strip() if vf.is_file() else ""
    check(v == ver, "installed version equals the module", v or "no VERSION file", warn=True)
    ap = PROGDATA / "updates" / "applied.json"
    try:
        check(json.loads(ap.read_text())["installed_version"] == ver, "applied.json agrees", warn=True)
    except Exception:  # noqa: BLE001
        add("WARN", "applied.json readable")
    hist = PROGDATA / "updates" / "history.log"
    last = hist.read_text(errors="replace").strip().splitlines()[-1] if hist.is_file() else ""
    check(" OK " in last, "last update in history.log succeeded", last[:80], warn=True)
    rc, out, _ = run(["sc", "query", "ChicagoAccessHub"], timeout=30)
    check("RUNNING" in out, "Hub service is running")
    import urllib.error
    import urllib.request
    for path, ok_codes in (("/health", (200,)), ("/login", (200,)), ("/dashboard", (200, 302, 401, 403)), ("/api/dashboard/contacts", (401, 403))):
        try:
            with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8000" + path), timeout=15) as r:
                code = r.status
        except urllib.error.HTTPError as e:
            code = e.code
        except Exception as e:  # noqa: BLE001
            code = str(e)[:40]
        check(code in ok_codes, f"GET {path}", str(code), warn=path != "/health")
    for k in ("ACCESS_DB_PATH", "DASHBOARD_PASSWORD", "PUBLIC_APP_URL"):
        check(bool(env_value(k)), f"hub.env has {k} set", warn=True)
    for k in ("FOLLOWUP_SECRET", "FOLLOWUP_PULL_KEY"):
        check(bool(env_value(k)), f"hub.env has {k} set (follow-up page)", warn=True)
    lg = PROGDATA / "logs" / "hub.log"
    if lg.is_file():
        cut = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        bad = [l for l in lg.read_text(errors="replace").splitlines() if l[:10] >= cut and re.search(r" (ERROR|CRITICAL) |Traceback", l)]
        check(not bad, "no ERROR/CRITICAL/Traceback in hub.log for the last day", f"{len(bad)} lines; first: {bad[0][:110]}" if bad else "", warn=True)
    for name in ("timesheet.db", "mirror.db"):
        p = PROGDATA / name
        if p.is_file():
            try:
                con = ro_sqlite(p)
                res = con.execute("PRAGMA integrity_check").fetchone()[0]
                check(res == "ok", f"{name} integrity_check", res)
                con.close()
            except Exception as e:  # noqa: BLE001
                check(False, f"{name} opens", str(e)[:100])
        else:
            add("FAIL", f"{name} exists")


# ---------------------------------------------------------------------------------------------------------- E hub db vs access
def section_hubdb_vs_access(db: Path | None):
    sec("E. Hub database against Access")
    p = PROGDATA / "timesheet.db"
    if not p.is_file():
        add("SKIP", "timesheet.db not found")
        return
    t = ro_sqlite(p)
    t.row_factory = sqlite3.Row
    tabs = {r[0] for r in t.execute("select name from sqlite_master where type='table'")}
    for need in ("employees", "clock_events", "entries", "clock_punch_log", "jobs", "settings"):
        check(need in tabs, f"timesheet.db has table {need}")
    n = t.execute("select count(*) from clock_events").fetchone()[0]
    check(n >= 6000, "clock history is in the Hub database", f"{n:,} punches")
    emps = t.execute("select name, contact_id, pin_hash, active from employees").fetchall()
    act = [e for e in emps if e["active"] and not is_test(e["name"])]
    tests = [e["name"] for e in emps if e["active"] and is_test(e["name"])]
    check(all(e["pin_hash"] for e in act), "every real active employee has a PIN set", ", ".join(e["name"] for e in act if not e["pin_hash"]), warn=True)
    check(all(e["contact_id"] for e in act), "every real active employee is linked to an Access contact", ", ".join(e["name"] for e in act if not e["contact_id"]), warn=True)
    add("PASS" if not tests else "WARN", "no test accounts active in this PC's Hub (Alpha, Bravo, Preview ...)", ", ".join(tests) + " (dev PC only; the client's seed is checked in F)" if tests else "")
    if db and db.is_file():
        import pyodbc
        c = pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={db};ReadOnly=1;")
        cur = c.cursor()
        cids = {r[0] for r in cur.execute("SELECT ID FROM T_Contacts")}
        bad = [e["name"] for e in emps if e["contact_id"] and e["contact_id"] not in cids]
        check(not bad, "every linked contact number exists in Access", ", ".join(bad), warn=True)
        have = set()
        for r in cur.execute("SELECT Employee_ID, Clock_Date FROM T_EmployeeClocking"):
            if r[1]:
                have.add((r[0], r[1].strftime("%Y-%m-%d")))
        for r in cur.execute("SELECT Employee_ID, Dt_Date FROM T_TimeSheetClocking"):
            if r[1]:
                have.add((r[0], r[1].strftime("%Y-%m-%d")))
        cmap = {e["name"]: e["contact_id"] for e in emps if e["contact_id"]}
        tot = miss_closed = miss_open = 0
        for r in t.execute("select employee, work_date, clock_in, clock_out from clock_events"):
            cid = cmap.get(r["employee"])
            low = r["employee"].lower()
            if not cid or not (r["clock_in"] or r["clock_out"]) or low in ("alpha", "bravo") or low.startswith(("zz test", "preview")):
                continue
            tot += 1
            if (cid, r["work_date"]) not in have:
                if r["clock_out"]:
                    miss_closed += 1
                else:
                    miss_open += 1
        pct = 100.0 * (tot - miss_closed - miss_open) / tot if tot else 100.0
        check(miss_closed == 0, "every finished Hub punch (named workers) is in Access",
              f"{tot - miss_closed - miss_open}/{tot} = {pct:.1f}%; {miss_closed} finished and {miss_open} open punches missing", warn=True)
        mp = PROGDATA / "mirror.db"
        if mp.is_file():
            m = ro_sqlite(mp)
            try:
                mc = m.execute("select count(*) from contacts").fetchone()[0]
                ac = len(cids)
                check(abs(mc - ac) <= max(3, ac * 0.01), "Hub contact copy matches Access", f"Hub {mc} vs Access {ac}", warn=True)
            except sqlite3.Error as e:
                add("WARN", "contact copy readable", str(e)[:80])
        c.close()
    else:
        add("SKIP", "Access comparison", "no database")


# ---------------------------------------------------------------------------------------------------------- F seed
def section_seed():
    sec("F. Fresh-install seed (what a new client install starts with)")
    p = REPO / "deploy" / "installer" / "seed" / "timesheet.db"
    if not check(p.is_file(), "seed timesheet.db exists"):
        return
    s = ro_sqlite(p)
    check(s.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "seed integrity_check")
    n = s.execute("select count(*) from clock_events").fetchone()[0]
    check(n >= 6000, "seed carries the clock history", f"{n:,} punches")
    names = [r[0] for r in s.execute("select name from employees")]
    check(len(names) > 0, "seed has the employees", str(len(names)))
    check(not [x for x in names if is_test(x)], "seed has no test accounts", ", ".join(x for x in names if is_test(x)))
    tev = s.execute("select count(*) from clock_events where lower(employee) in ('alpha','bravo') or lower(employee) like 'preview%' or lower(employee) like 'zz test%'").fetchone()[0]
    check(tev == 0, "seed has no test punches", str(tev))
    tj = s.execute("select count(*) from jobs where job_name like 'ZZ%'").fetchone()[0]
    check(tj == 0, "seed has no test jobs", str(tj))
    try:
        hub_last = ro_sqlite(PROGDATA / "timesheet.db").execute("select max(work_date) from clock_events").fetchone()[0]
        seed_last = s.execute("select max(work_date) from clock_events").fetchone()[0]
        check(seed_last == hub_last, "seed history ends on the same day as this PC's Hub history", f"seed {seed_last}, Hub {hub_last}", warn=True)
    except Exception:  # noqa: BLE001
        pass
    tabs = {r[0] for r in s.execute("select name from sqlite_master where type='table'")}
    add("PASS", "clock_punch_log table", "in the seed" if "clock_punch_log" in tabs else "not in the seed: the Hub creates it on first start (checked by the smoke test)")


# ---------------------------------------------------------------------------------------------------------- G manager
def section_manager(ver: str):
    sec("G. Access Hub Manager exe (in the delivery folder)")
    exe = DIST / f"AccessHub-Update-v{ver}" / "AccessHub-Manager.exe"
    if not exe.is_file():
        add("FAIL", "AccessHub-Manager.exe present")
        return
    rc, out, _ = run([str(exe), "--selftest"], timeout=90)
    try:
        j = json.loads(out.strip().splitlines()[-1])
        bad = [k for k, v in j.items() if v is False]
        check(rc == 0 and not bad, "exe selftest", "failing: " + ", ".join(bad) if bad else json.dumps(j)[:100])
    except Exception:  # noqa: BLE001
        check(False, "exe selftest prints its result", out[-120:])
    rc, out, _ = run([str(PY), "-m", "pytest", "deploy/manager/tests", "deploy/installer/hub_update", "-q"], timeout=600)
    check(rc == 0, "Manager and updater engine tests", out.strip().splitlines()[-1] if out.strip() else "")
    rc, out, _ = run(["git", "log", "-1", "--format=%ct", "--", "deploy/manager"], timeout=30)
    try:
        check(not (int(out.strip()) > exe.stat().st_mtime), "exe is newer than the last change to its source", warn=True)
    except ValueError:
        pass
    add("WARN", "the Manager exe needs a hands-on run on a client-like PC", "see AccessHub-Manager-CHECKLIST.md (window, UAC, mapped drive cannot be automated)")


# ---------------------------------------------------------------------------------------------------------- H suites
def section_suites():
    sec("H. Source test suites (run one after another)")
    suites = [("Hub (access-hub)", [str(PY), "-m", "pytest", "-q", "-p", "no:cacheprovider"], REPO / "access-hub"),
              ("Timesheet", [str(PY), "-m", "pytest", "Timesheet/tests", "-q", "-p", "no:cacheprovider"], REPO),
              ("Installer", [str(PY), "-m", "pytest", "-q", "-p", "no:cacheprovider"], REPO / "deploy" / "installer"),
              ("Database Changes tool", [str(PY), "-m", "pytest", "deploy/database-changes", "-q", "-p", "no:cacheprovider"], REPO)]
    for name, cmd, cwd in suites:
        try:
            rc, out, secs = run(cmd, cwd=cwd, timeout=3000)
        except subprocess.TimeoutExpired:
            add("FAIL", f"{name} suite", "timed out")
            continue
        tail = [l for l in out.strip().splitlines() if re.search(r"passed|failed|error", l)]
        check(rc == 0, f"{name} suite", f"{(tail[-1] if tail else out[-100:]).strip()} in {secs/60:.1f} min")


# ---------------------------------------------------------------------------------------------------------- I smoke
def section_smoke(ver: str):
    sec("I. Frozen-exe smoke test in a sandbox (the exact module that goes to the client)")
    sm = REPO / ".claude" / f"pkg_{ver.replace('.', '')}_smoke.py"
    if not sm.is_file():
        add("FAIL", "smoke script exists", sm.name)
        return
    try:
        rc, out, secs = run([str(PY), str(sm)], timeout=2400)
    except subprocess.TimeoutExpired:
        add("FAIL", "smoke test", "timed out")
        return
    p = sum(1 for l in out.splitlines() if l.startswith("PASS"))
    f = [l for l in out.splitlines() if l.startswith("FAIL")]
    check(rc == 0 and not f and p > 0, "smoke test", f"{p} passed, {len(f)} failed in {secs/60:.1f} min" + (": " + f[0][:100] if f else ""))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--version")
    ap.add_argument("--quick", action="store_true", help="skip the test suites and the smoke test")
    ap.add_argument("--access-db", help="back-end .accdb (default: ACCESS_DB_PATH of the installed Hub)")
    a = ap.parse_args()
    pk = newest_package()
    ver = a.version or (re.search(r"AccessHub-Update-(.+)\.hubpkg", pk.name).group(1) if pk else "")
    if not ver:
        print("No package found in dist\\modules.")
        return 1
    dbp = Path(a.access_db or env_value("ACCESS_DB_PATH") or r"Z:\Database\DBMS_be.accdb")
    started = time.time()
    print(f"Release preflight for {ver}   (read-only; report: dist\\RELEASE-READINESS-{ver}.md)")
    section_package(ver)
    section_docs(ver)
    section_access(dbp)
    section_hub(ver)
    section_hubdb_vs_access(dbp)
    section_seed()
    section_manager(ver)
    if not a.quick:
        section_suites()
        section_smoke(ver)
    else:
        sec("H/I. Test suites and smoke test")
        add("SKIP", "skipped by --quick")
    cnt = {s: sum(1 for r in rows if r[1] == s) for s in ("PASS", "WARN", "FAIL", "SKIP")}
    verdict = "**NOT READY: fix the FAIL items.**" if cnt["FAIL"] else ("**Ready to send. Read the WARN items first.**" if cnt["WARN"] else "**Ready to send.**")
    lines = [f"# Release readiness: {ver}", "",
             f"Run {time.strftime('%Y-%m-%d %H:%M')} on {os.environ.get('COMPUTERNAME', 'this PC')}, {(time.time()-started)/60:.1f} min. "
             f"**{cnt['PASS']} pass, {cnt['WARN']} warn, {cnt['FAIL']} fail, {cnt['SKIP']} skipped.**", "", "Verdict: " + verdict, ""]
    cur = None
    for s, st, n, d in rows:
        if s != cur:
            lines += ["", f"## {s}", "", "| | Check | Detail |", "|---|---|---|"]
            cur = s
        lines.append(f"| {st} | {n} | {d.replace('|', '/')} |")
    out = DIST / f"RELEASE-READINESS-{ver}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{cnt['PASS']} pass, {cnt['WARN']} warn, {cnt['FAIL']} fail, {cnt['SKIP']} skipped.  Report: {out}")
    return 1 if cnt["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
