"""Departments (class.dept.php)."""

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from osticket.models import (
    Department,
    Email,
    EmailTemplateGroup,
    Filter,
    FilterAction,
    HelpTopic,
    Role,
    Schedule,
    Sla,
    Staff,
    StaffDeptAccess,
    Task,
    Ticket,
)

from . import actions, richtext
from .admin_common import clean_name, full_name
from .directory import invalid
from .i18n.current import say
from .problems import Problem

MEMBERS_ONLY, NO_AUTO_CLAIM, ACTIVE, ARCHIVED, PRIMARY_ONLY, NO_REOPEN_ASSIGN = 0x1, 0x2, 0x4, 0x8, 0x10, 0x20
ASSIGNMENT = {"all": 0, "members": MEMBERS_ONLY, "primary": PRIMARY_ONLY}
STATUS = {"active": ACTIVE, "archived": ARCHIVED, "disabled": 0}
ALERTS = ((2, "No one (disable Alerts and Notices)"), (3, "Admin Email Only"), (0, "Department members only"),
          (1, "Department and extended access members"))
MEMBER_ALERTS = 0x1
FILTER_INACTIVE_DEPT = 0x2
RELATED = {"sla": Sla, "schedule": Schedule, "manager": Staff, "email": Email, "template": EmailTemplateGroup,
           "autoresponse_email": Email}
COLUMN = {"sla": "sla", "schedule": "schedule", "manager": "manager", "email": "email", "template": "tpl",
          "autoresponse_email": "autoresp_email"}


def default_id() -> int:
    return int(actions.core_config("default_dept_id", 0) or 0)


def find(pk: int) -> Department:
    dept = Department.objects.filter(pk=pk).first()
    if dept is None:
        raise Problem(404, "not-found", "Unknown or invalid department")
    return dept


def status_of(dept: Department) -> str:
    return "active" if dept.flags & ACTIVE else "archived" if dept.flags & ARCHIVED else "disabled"


def full_names() -> dict[int, str]:
    rows = {d.pk: d for d in Department.objects.all()}

    def full(dept, seen=()):
        parent = rows.get(dept.pid_id)
        if parent is None or parent.pk in seen:
            return dept.name
        return f"{full(parent, (*seen, dept.pk))} / {dept.name}"

    return {pk: full(d) for pk, d in rows.items()}


def listed(ordering: str) -> list[dict]:
    keys = ("name", "status", "public", "members", "email", "manager", "created")
    key = ordering.lstrip("-")
    if key not in keys:
        raise Problem(422, "invalid", say('ordering must be one of %s', ', '.join(keys)))
    names, default = full_names(), default_id()
    counts = dict(Staff.objects.values_list("dept_id").annotate(n=Count("pk")))
    rows = []
    for d in Department.objects.select_related("email", "manager"):
        address = f"{d.email.name} <{d.email.email}>" if d.email and d.email.name else d.email.email if d.email else ""
        rows.append({"id": d.pk, "name": names[d.pk], "status": status_of(d), "public": bool(d.ispublic),
                     "members": counts.get(d.pk, 0), "email": address,
                     "manager": full_name(d.manager) if d.manager else "", "default": d.pk == default, "created": d.created})
    rows.sort(key=lambda r: r[key].lower() if isinstance(r[key], str) else r[key], reverse=ordering.startswith("-"))
    return rows


def _members(dept: Department) -> list[dict]:
    extended = {a.staff_id: a for a in StaffDeptAccess.objects.filter(dept_id=dept.pk)}
    out = []
    for a in Staff.objects.filter(pk__in=[*extended, *Staff.objects.filter(dept_id=dept.pk).values_list("pk", flat=True)]
                                  ).order_by("firstname", "lastname", "pk"):
        primary = a.dept_id == dept.pk
        access = extended.get(a.pk)
        out.append({"id": a.pk, "name": full_name(a), "primary": primary,
                    "role": a.role_id if primary else access.role_id,
                    "alerts": bool(access and access.flags & MEMBER_ALERTS)})
    return out


def _named(model, label) -> list[dict]:
    return [{"id": o.pk, "name": label(o)} for o in model.objects.order_by("pk")]


def form(pk: int | None) -> dict:
    names = full_names()
    out: dict = {
        "parents": [{"id": d.pk, "name": names[d.pk]} for d in Department.objects.filter(ispublic=1).order_by("name")
                    if d.pk != pk],
        "slas": _named(Sla, lambda o: o.name), "schedules": _named(Schedule, lambda o: o.name),
        "agents": _named(Staff, full_name), "roles": _named(Role, lambda o: o.name),
        "emails": _named(Email, lambda o: f"{o.name} <{o.email}>" if o.name else o.email),
        "templates": [{"id": o.pk, "name": o.name} for o in EmailTemplateGroup.objects.filter(isactive=1).order_by("name")],
        "alert_modes": [{"id": k, "name": n} for k, n in ALERTS], "values": None,
    }
    if pk:
        d = find(pk)
        flags = d.flags or 0
        out["values"] = {
            "id": d.pk, "name": d.name, "parent": d.pid_id, "status": status_of(d), "public": bool(d.ispublic),
            **{key: getattr(d, f"{column}_id") or None for key, column in COLUMN.items()},
            "assignment": "members" if flags & MEMBERS_ONLY else "primary" if flags & PRIMARY_ONLY else "all",
            "disable_auto_claim": bool(flags & NO_AUTO_CLAIM), "disable_reopen_auto_assign": bool(flags & NO_REOPEN_ASSIGN),
            "ticket_auto_response": bool(d.ticket_auto_response), "message_auto_response": bool(d.message_auto_response),
            "alert_mode": d.group_membership, "signature": richtext.clean(d.signature or ""),
            "members": _members(d), "default": d.pk == default_id(),
        }
    return out


def _path(dept: Department) -> str:
    ids, current = [dept.pk], dept
    while current.pid_id and current.pid_id not in ids:
        ids.append(current.pid_id)
        current = Department.objects.filter(pk=current.pid_id).first()
        if current is None:
            break
    return "/" + "".join(f"{i}/" for i in reversed(ids))


def _repath(dept: Department, seen: set[int]) -> None:
    path = _path(dept)
    Department.objects.filter(pk=dept.pk).update(path=path)
    dept.path = path
    for child in Department.objects.filter(pid=dept.pk):
        if child.pk not in seen:
            _repath(child, seen | {child.pk})


def _flag_filters(dept_id: int, inactive: bool) -> None:
    """Filters that send tickets to the department are marked while it is not active."""
    ids = FilterAction.objects.filter(type="dept", configuration=f'{{"dept_id":{dept_id}}}').values_list("filter_id", flat=True)
    for rule in Filter.objects.filter(pk__in=list(ids)):
        flags = rule.flags or 0
        rule.flags = flags | FILTER_INACTIVE_DEPT if inactive else flags & ~FILTER_INACTIVE_DEPT
        rule.save()


def _save_members(dept: Department, members: list[dict]) -> None:
    wanted = {m["id"]: m for m in members}
    agents = {a.pk: a for a in Staff.objects.filter(pk__in=wanted)}
    roles = set(Role.objects.values_list("pk", flat=True))
    for staff_id, member in wanted.items():
        if staff_id not in agents:
            raise invalid("members", "No such agent")
        if member.get("role") not in roles:
            raise invalid("members", "Select a valid role")
    StaffDeptAccess.objects.filter(dept_id=dept.pk).exclude(staff_id__in=list(wanted)).delete()
    for staff_id, member in wanted.items():
        if agents[staff_id].dept_id == dept.pk:
            if agents[staff_id].role_id != member["role"]:
                Staff.objects.filter(pk=staff_id).update(role=member["role"], updated=timezone.now())
            continue
        flags = MEMBER_ALERTS if member.get("alerts") else 0
        rows = StaffDeptAccess.objects.filter(dept_id=dept.pk, staff_id=staff_id)
        if rows.exists():
            rows.update(role=member["role"], flags=flags)
        else:
            StaffDeptAccess.objects.create(dept_id=dept.pk, staff_id=staff_id, role_id=member["role"], flags=flags)


@transaction.atomic
def save(dept: Department | None, data: dict) -> Department:
    new = dept is None
    now = timezone.now()
    if new:
        dept = Department(pid=None, tpl=None, sla=None, schedule=None, email=None, autoresp_email=None, manager=None,
                          flags=ACTIVE, name="", signature="", ispublic=1, group_membership=1, ticket_auto_response=1,
                          message_auto_response=1, path="/", created=now)
    default = not new and dept.pk == default_id()
    if "parent" in data:
        parent = None
        if data["parent"]:
            parent = find(data["parent"])
            if not parent.flags & ACTIVE:
                raise invalid("parent", "Parent Department selected must be active")
            if not new and (parent.pk == dept.pk or f"/{dept.pk}/" in _path(parent)):
                raise invalid("parent", "Parent Department cannot contain the current Department")
        dept.pid = parent
    if new or "name" in data or "parent" in data:
        name = clean_name(data.get("name", dept.name), "Department", 128)
        same = Department.objects.filter(name__iexact=name).exclude(pk=dept.pk)
        same = same.filter(pid=dept.pid_id) if dept.pid_id else same.filter(pid__isnull=True)
        if same.exists():
            raise invalid("name", "Department already exists")
        dept.name = name
    if "public" in data:
        if default and not data["public"]:
            raise invalid("public", "System default department cannot be private")
        dept.ispublic = int(data["public"])
    for key, model in RELATED.items():
        if key in data:
            value = data[key]
            related = model.objects.filter(pk=value).first() if value else None
            if value and related is None:
                raise invalid(key, "Unknown selection")
            setattr(dept, COLUMN[key], related)
    flags = dept.flags or 0
    if "status" in data:
        if default and data["status"] != "active":
            raise invalid("status", "The default department has to stay active")
        flags = flags & ~(ACTIVE | ARCHIVED) | STATUS[data["status"]]
    if "assignment" in data:
        flags = flags & ~(MEMBERS_ONLY | PRIMARY_ONLY) | ASSIGNMENT[data["assignment"]]
    for key, bit in (("disable_auto_claim", NO_AUTO_CLAIM), ("disable_reopen_auto_assign", NO_REOPEN_ASSIGN)):
        if key in data:
            flags = flags | bit if data[key] else flags & ~bit
    dept.flags = flags
    for key in ("ticket_auto_response", "message_auto_response"):
        if key in data:
            setattr(dept, key, int(data[key]))
    if "alert_mode" in data:
        dept.group_membership = data["alert_mode"]
    if "signature" in data:
        dept.signature = richtext.clean(data["signature"])
    dept.updated = now
    dept.save()
    _repath(dept, {dept.pk})
    _flag_filters(dept.pk, not dept.flags & ACTIVE)
    if "members" in data:
        _save_members(dept, data["members"])
    return dept


def act(pk: int, action: str) -> None:
    dept = find(pk)
    if dept.pk == default_id():
        raise Problem(409, "default-department", "You cannot disable/delete a default department. "
                                                 "Select a new default department and try again.")
    if action == "delete":
        delete(dept)
        return
    if action in ("make_public", "make_private"):
        dept.ispublic = int(action == "make_public")
    else:
        status = {"enable": "active", "disable": "disabled", "archive": "archived"}[action]
        dept.flags = (dept.flags or 0) & ~(ACTIVE | ARCHIVED) | STATUS[status]
        _flag_filters(dept.pk, status != "active")
    dept.updated = timezone.now()
    dept.save()


@transaction.atomic
def delete(dept: Department) -> None:
    """Only a department without agents; its tickets and tasks go to the default department."""
    if Staff.objects.filter(dept_id=dept.pk).exists():
        raise Problem(409, "in-use", "Departments with agents cannot be deleted.")
    default = find(default_id())
    Ticket.objects.filter(dept_id=dept.pk).update(dept=default)
    Task.objects.filter(dept_id=dept.pk).update(dept=default)
    HelpTopic.objects.filter(dept_id=dept.pk).update(dept=None)
    Email.objects.filter(dept_id=dept.pk).update(dept=None)
    StaffDeptAccess.objects.filter(dept_id=dept.pk).delete()
    Department.objects.filter(pid=dept.pk).update(pid=None)
    children = list(Department.objects.filter(pid__isnull=True).exclude(pk=dept.pk))
    pk = dept.pk
    dept.delete()
    for child in children:
        if child.path.startswith("/") and f"/{pk}/" in child.path:
            _repath(child, {child.pk})
