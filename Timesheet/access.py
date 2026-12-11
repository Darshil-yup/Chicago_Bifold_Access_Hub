"""
Who may see and change what in the timesheet app.

The client's "Access Permission Level" workbook is the default for each role. For every "table" (Time Log, Clock Log,
Time Off Log, Job Hours Log, Project Status) and permission (view / edit, current / previous week) it says whether the
role may use it on their own records (Self) and on other people's (Others). An admin can then change that for one worker
on the dashboard (tick the tables and their read / write access); those per-worker changes are kept as overrides.

The record is in Access (T_Timesheet_AccessRoles for the role defaults, T_Timesheet_AccessUsers for the overrides, see
access-hub/access_perms.py); the Hub keeps a copy in timesheet.db (access_roles / access_overrides). The defaults below are
used until Access has rows, and seed Access the first time.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from . import weeks

TIME, CLOCK, TIMEOFF, JOBS, STATUS = "TimeLog", "ClockLog", "TimeOffLog", "JobHoursLog", "ProjectStatus"

# resource -> (label, [(permission, label)])
RESOURCES = {
    TIME: ("Time Log", [("ViewCurrent", "View current week"), ("ViewPrevious", "View previous weeks"),
                        ("EditCurrent", "Edit current week"), ("EditPrevious", "Edit previous weeks")]),
    CLOCK: ("Clock Log", [("ViewCurrent", "View current week"), ("ViewPrevious", "View previous weeks"),
                          ("EditCurrent", "Edit current week"), ("EditPrevious", "Edit previous weeks")]),
    TIMEOFF: ("Time Off Log", [("ViewCurrent", "View current week"), ("ViewPrevious", "View previous weeks"),
                               ("EditCurrent", "Edit current week"), ("EditPrevious", "Edit previous weeks")]),
    JOBS: ("Job Hours Log", [("ViewCurrent", "View current week"), ("ViewPrevious", "View previous weeks")]),
    STATUS: ("Project Status", [("View", "View"), ("Edit", "Edit")]),
}
# The workbook's other pages: one "Status" column (yes/no), no Self / Others split, like Project Status. Recorded and editable here;
# no page enforces them yet.
_VC = [("View", "View"), ("Create", "Create")]
SINGLE_RESOURCES = {
    "Contacts": ("Contacts", _VC), "Invoice": ("Invoice", _VC),
    "ProjectManagement": ("Project Management", _VC + [("EditSections", "Edit specific sections")]),
    "InquiryList": ("Inquiry List", _VC), "PartsList": ("Parts List", _VC), "PurchaseDocuments": ("Purchase Documents List", _VC),
    "InventoryLog": ("Inventory Log", _VC), "InventoryCost": ("Inventory Cost", _VC),
    "YoutubeVideos": ("Youtube Videos", _VC), "Tutorials": ("Tutorials Training", _VC), "Dashboard": ("Dashboard", _VC),
    "Prices": ("Prices", [("View", "View prices")]),     # the client's rule: Employee, Supervisor and Manager see no price in any module
}
RESOURCES.update(SINGLE_RESOURCES)
SINGLE = frozenset({STATUS, *SINGLE_RESOURCES})
_SINGLE_ORDER = [(res, perm) for res, (_l, perms) in SINGLE_RESOURCES.items() for perm, _x in perms]
# per role, the workbook's Status cells in _SINGLE_ORDER: Contacts V C, Invoice V C, Project Mgmt V C Edit-specific, Inquiry V C, Parts V C,
# Purchase V C, Inventory Log V C, Inventory Cost V C, Youtube V C, Tutorials V C, Dashboard V C, Prices V
_SINGLE_DEFAULTS = {
    "Employee":   (1, 0,  0, 0,  1, 0, 1,  0, 0,  1, 0,  1, 0,  1, 1,  0, 0,  1, 0,  1, 0,  1, 0, 0),
    "Supervisor": (1, 0,  0, 0,  1, 0, 1,  0, 0,  1, 0,  1, 0,  1, 1,  0, 0,  1, 0,  1, 0,  1, 0, 0),
    "Accountant": (1, 0,  1, 0,  1, 0, 0,  1, 0,  1, 0,  1, 0,  1, 0,  0, 0,  1, 0,  1, 0,  1, 0, 1),
    "Sales":      (1, 1,  1, 0,  1, 0, 0,  1, 1,  1, 0,  1, 0,  1, 0,  0, 0,  1, 0,  1, 0,  1, 0, 1),
    "Data Entry": (1, 1,  0, 0,  1, 0, 0,  1, 0,  1, 1,  1, 1,  1, 1,  0, 0,  1, 1,  1, 1,  1, 1, 1),
    "Admin":      (1, 1,  1, 1,  1, 1, 1,  1, 1,  1, 1,  1, 1,  1, 1,  1, 1,  1, 1,  1, 1,  1, 1, 1),
}
ROLES =("Employee", "Supervisor", "Accountant", "Sales", "Data Entry", "Admin")
# the roles the timesheet already had that the workbook does not list use the nearest row
ROLE_ALIAS = {"employee": "Employee", "supervisor": "Supervisor", "accountant": "Accountant", "manager": "Accountant",
              "payroll": "Accountant", "sales": "Sales", "dataentry": "Data Entry", "data entry": "Data Entry", "data_entry": "Data Entry",
              "admin": "Admin"}


def _grid(rows: dict) -> dict:
    return {(r, p): v for (r, p), v in rows.items()}


def _four(vc, vp, ec, ep):
    return {"ViewCurrent": vc, "ViewPrevious": vp, "EditCurrent": ec, "EditPrevious": ep}


def _build() -> dict:
    """The workbook, as (self, others) pairs."""
    emp = {TIME: _four((1, 0), (1, 0), (1, 0), (0, 0)), CLOCK: _four((1, 0), (1, 0), (0, 0), (0, 0)),
           TIMEOFF: _four((1, 0), (1, 0), (1, 0), (0, 0)), JOBS: {"ViewCurrent": (1, 0), "ViewPrevious": (1, 0)},
           STATUS: {"View": (1, 1), "Edit": (0, 0)}}
    sup = {TIME: _four((1, 1), (1, 1), (1, 0), (0, 0)), CLOCK: _four((1, 1), (1, 1), (0, 0), (0, 0)),
           TIMEOFF: _four((1, 1), (1, 1), (1, 0), (0, 0)), JOBS: {"ViewCurrent": (1, 1), "ViewPrevious": (1, 1)},
           STATUS: {"View": (1, 1), "Edit": (0, 0)}}
    acc = {TIME: _four((1, 1), (1, 1), (1, 1), (0, 0)), CLOCK: _four((1, 1), (1, 1), (0, 0), (0, 0)),
           TIMEOFF: _four((1, 1), (1, 1), (1, 1), (0, 0)), JOBS: {"ViewCurrent": (1, 1), "ViewPrevious": (1, 1)},
           STATUS: {"View": (1, 1), "Edit": (0, 0)}}
    adm = {TIME: _four((1, 1), (1, 1), (1, 1), (1, 1)), CLOCK: _four((1, 1), (1, 1), (1, 1), (1, 1)),      # the admin edits anyone's clock, this week or earlier
           TIMEOFF: _four((1, 1), (1, 1), (1, 1), (1, 1)), JOBS: {"ViewCurrent": (1, 1), "ViewPrevious": (1, 1)},
           STATUS: {"View": (1, 1), "Edit": (1, 1)}}
    out = {"Employee": emp, "Supervisor": sup, "Accountant": acc, "Sales": emp, "Data Entry": emp, "Admin": adm}
    out = {role: dict(grid) for role, grid in out.items()}       # Sales and Data Entry share Employee's dict above; copy before adding to it
    for role, values in _SINGLE_DEFAULTS.items():
        for (res, perm), v in zip(_SINGLE_ORDER, values):
            out[role].setdefault(res, {})[perm] = (v, v)         # one yes/no: the same answer for Self and Others
    return out


_DEFAULTS = _build()


def default_rows() -> list[dict]:
    """The workbook as rows for Access / the cache: role, resource, permission, self, others."""
    out = []
    for role in ROLES:
        for res, (_label, perms) in RESOURCES.items():
            for perm, _l in perms:
                s, o = _DEFAULTS[role][res][perm]
                out.append({"role": role, "resource": res, "permission": perm, "self": s, "others": o})
    return out


def role_rows() -> list[dict]:
    """The role names in the workbook's order, for T_Access_Roles in Access."""
    return [{"role": r, "sort": i} for i, r in enumerate(ROLES, 1)]


def module_rows() -> list[dict]:
    """Every module and each permission that can be ticked on it, for T_Access_Modules in Access. scope: Self/Others or one yes/no."""
    out, i = [], 0
    for res, (label, perms) in RESOURCES.items():
        for perm, plabel in perms:
            i += 1
            out.append({"resource": res, "module": label, "permission": perm, "permission_name": plabel,
                        "scope": "Single" if res in SINGLE else "Self/Others", "sort": i})
    return out


def role_name(role: Optional[str]) -> str:
    return ROLE_ALIAS.get((role or "employee").strip().lower(), "Employee")


def role_defaults(conn, role: Optional[str]) -> dict:
    """{(resource, permission): (self, others)} for a role - from the Hub's copy of Access, else the workbook defaults."""
    name = role_name(role)
    out = {(r, p): v for r, perms in _DEFAULTS[name].items() for p, v in perms.items()}
    if conn is not None:
        try:
            for r in conn.execute("SELECT resource, permission, allow_self, allow_others FROM access_roles WHERE role = ?", (name,)):
                if (r["resource"], r["permission"]) in out:
                    out[(r["resource"], r["permission"])] = (1 if r["allow_self"] else 0, 1 if r["allow_others"] else 0)
        except Exception:  # noqa: BLE001 - table not there yet: the workbook defaults stand
            pass
    if (role or "").strip().lower() == "manager":       # Manager borrows the Accountant's rows but, like Employee and Supervisor, sees no prices
        out[("Prices", "View")] = (0, 0)
    return out


def overrides_for(conn, employee: str) -> dict:
    out = {}
    if conn is not None and employee:
        try:
            for r in conn.execute("SELECT resource, permission, allow_self, allow_others FROM access_overrides WHERE employee = ?", (employee,)):
                out[(r["resource"], r["permission"])] = (1 if r["allow_self"] else 0, 1 if r["allow_others"] else 0)
        except Exception:  # noqa: BLE001
            pass
    return out


def effective(conn, employee: str, role: Optional[str]) -> dict:
    """What this worker may do: the role's defaults with this worker's own changes laid over them."""
    eff = role_defaults(conn, role)
    eff.update(overrides_for(conn, employee))
    return eff


def can(conn, employee: str, role: Optional[str], resource: str, permission: str, *, others: bool) -> bool:
    s, o = effective(conn, employee, role).get((resource, permission), (0, 0))
    return bool(o if others else s)


def week_kind(week: date, today: Optional[date] = None, unlocked: bool = False) -> str:
    """'Current' for this week (or a past week an approver has unlocked), 'Previous' for any other."""
    today = today or date.today()
    return "Current" if (week == weeks.week_start(today) or unlocked or week > weeks.week_start(today)) else "Previous"


def can_view(conn, employee, role, resource, *, others: bool, week: Optional[date] = None, unlocked: bool = False,
             today: Optional[date] = None) -> bool:
    if resource == STATUS:
        return can(conn, employee, role, STATUS, "View", others=others)
    kind = week_kind(week, today, unlocked=unlocked) if week else "Current"
    return can(conn, employee, role, resource, "View" + kind, others=others)


def can_edit(conn, employee, role, resource, *, others: bool, week: Optional[date] = None, unlocked: bool = False,
             today: Optional[date] = None) -> bool:
    if resource == STATUS:
        return can(conn, employee, role, STATUS, "Edit", others=others)
    kind = week_kind(week, today, unlocked=unlocked) if week else "Current"
    return can(conn, employee, role, resource, "Edit" + kind, others=others)


def caps(conn, employee: str, role: Optional[str]) -> dict:
    """The few yes/no facts the pages need to decide which tabs and buttons to show."""
    e = effective(conn, employee, role)
    g = lambda r, p, i: bool(e.get((r, p), (0, 0))[i])  # noqa: E731
    return {
        "view_others_time": g(TIME, "ViewCurrent", 1), "view_others_time_previous": g(TIME, "ViewPrevious", 1),
        "edit_others_time": g(TIME, "EditCurrent", 1), "edit_others_time_previous": g(TIME, "EditPrevious", 1),
        "edit_self_time": g(TIME, "EditCurrent", 0), "view_self_time": g(TIME, "ViewCurrent", 0),
        "view_others_clock": g(CLOCK, "ViewCurrent", 1), "view_self_clock": g(CLOCK, "ViewCurrent", 0),
        "edit_self_clock": g(CLOCK, "EditCurrent", 0) or g(CLOCK, "EditPrevious", 0),
        "edit_others_clock": g(CLOCK, "EditCurrent", 1) or g(CLOCK, "EditPrevious", 1),
        "view_others_timeoff": g(TIMEOFF, "ViewCurrent", 1), "view_self_timeoff": g(TIMEOFF, "ViewCurrent", 0),
        "edit_self_timeoff": g(TIMEOFF, "EditCurrent", 0), "edit_others_timeoff": g(TIMEOFF, "EditCurrent", 1),
        "view_others_jobs": g(JOBS, "ViewCurrent", 1), "view_self_jobs": g(JOBS, "ViewCurrent", 0),
        "view_project_status": g(STATUS, "View", 0), "edit_project_status": g(STATUS, "Edit", 0),
    }
