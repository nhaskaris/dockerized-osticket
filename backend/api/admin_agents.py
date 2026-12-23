"""Agent accounts (class.staff.php, the adminagent* routes). Everything here changes who may do what, so the views
are for administrators only and one active administrator always remains."""

import json
import logging
import re
import secrets
import string

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import DatabaseError, transaction
from django.utils import timezone

from osticket.models import (
    Config,
    Department,
    Email,
    Role,
    Staff,
    StaffDeptAccess,
    Team,
    TeamMember,
    ThreadEntry,
    Ticket,
)

from . import ldap_auth, richtext
from .admin_common import full_name
from .admin_departments import ACTIVE, full_names
from .directory import invalid
from .i18n.current import say, tr
from .mail import system
from .mail.domain import accepts_mail
from .passwords import hash_new
from .phone import format_phone
from .problems import Problem

log = logging.getLogger("api.auth")
MEMBER_ALERTS = 0x1

# the permissions given to an agent directly, whatever the department
AGENT_PERMISSIONS = {
    "Users": [
        ("user.create", "Create", "Ability to add new users"),
        ("user.edit", "Edit", "Ability to manage user information"),
        ("user.delete", "Delete", "Ability to delete users"),
        ("user.manage", "Manage Account", "Ability to manage active user accounts"),
        ("user.dir", "User Directory", "Ability to access the user directory"),
    ],
    "Organizations": [
        ("org.create", "Create", "Ability to create new organizations"),
        ("org.edit", "Edit", "Ability to manage organizations"),
        ("org.delete", "Delete", "Ability to delete organizations"),
    ],
    "Knowledgebase": [("faq.manage", "FAQ", "Ability to add/update/disable/delete knowledgebase categories and FAQs")],
    "Miscellaneous": [
        ("emails.banlist", "Banlist", "Ability to add/remove emails from banlist via ticket interface"),
        ("search.all", "Search", "See all tickets in search results, regardless of access"),
        ("stats.agents", "Stats", "Ability to view stats of other agents in allowed departments"),
        ("visibility.agents", "Agent", "Ability to see Agents in all Departments"),
        ("visibility.departments", "Department", "Ability to see all Departments"),
    ],
}
KNOWN = [key for group in AGENT_PERMISSIONS.values() for key, _, _ in group]
NEW_AGENT = ["user.create", "user.edit", "user.delete", "user.manage", "user.dir", "org.create", "org.edit", "org.delete",
             "faq.manage", "visibility.departments", "visibility.agents"]
DEFAULTS = {"isadmin": False, "isactive": True, "isvisible": True, "onvacation": False, "assigned_only": False,
            "show_assigned_tickets": False, "max_page_size": 0, "auto_refresh_rate": 0, "default_signature_type": "none",
            "default_paper_size": "Letter", "phone": "", "mobile": "", "signature": "", "notes": "",
            "change_passwd": False, "passwd": None}  # nosec B105


def permission_groups() -> list[dict]:
    return [{"group": name, "permissions": [{"key": k, "title": t, "description": d} for k, t, d in perms]}
            for name, perms in AGENT_PERMISSIONS.items()]


def find(pk: int) -> Staff:
    staff = Staff.objects.filter(pk=pk).first()
    if staff is None:
        raise Problem(404, "not-found", "Unknown or invalid agent")
    return staff


def _json(value) -> dict:
    try:
        data = json.loads(value or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def held(staff) -> list[str]:
    granted = _json(staff.permissions)
    return [k for k in KNOWN if granted.get(k)]


def _stored(permissions) -> str:
    wanted = set(permissions)
    if unknown := wanted - set(KNOWN):
        raise invalid("permissions", say('Unknown permission: %s', sorted(unknown)[0]))
    return json.dumps({k: 1 for k in KNOWN if k in wanted}) if wanted else ""


def status_of(staff) -> str:
    return "active" if staff.isactive else "locked"


def listed(ordering: str, department: int | None, team: int | None) -> list[dict]:
    keys = ("name", "username", "status", "department", "created", "last_login")
    key = ordering.lstrip("-")
    if key not in keys:
        raise Problem(422, "invalid", say('ordering must be one of %s', ', '.join(keys)))
    agents = Staff.objects.all()
    if department:
        agents = agents.filter(dept_id=department)
    if team:
        agents = agents.filter(pk__in=list(TeamMember.objects.filter(team_id=team).values_list("staff_id", flat=True)))
    names = full_names()
    rows = [{"id": a.pk, "name": full_name(a), "username": a.username, "status": status_of(a), "vacation": bool(a.onvacation),
             "admin": bool(a.isadmin), "department": names.get(a.dept_id, ""), "department_id": a.dept_id,
             "created": a.created, "last_login": a.lastlogin} for a in agents]
    rows.sort(key=lambda r: (r[key] is not None, r[key].lower() if isinstance(r[key], str) else r[key] or 0),
              reverse=ordering.startswith("-"))
    return rows


def form(request_staff, pk: int | None) -> dict:
    agent = find(pk) if pk else None
    names = full_names()
    primary = [d for d in Department.objects.filter(ispublic=1).order_by("name") if d.flags & ACTIVE]
    ids = {d.pk for d in primary}
    if agent and agent.dept_id and agent.dept_id not in ids:
        ids.add(agent.dept_id)
    out: dict = {
        "departments": sorted(({"id": i, "name": names[i]} for i in ids if i in names), key=lambda r: r["name"].lower()),
        "all_departments": sorted(({"id": i, "name": n} for i, n in names.items()), key=lambda r: r["name"].lower()),
        "roles": [{"id": r.pk, "name": r.name} for r in Role.objects.order_by("name")],
        "teams": [{"id": t.pk, "name": t.name} for t in Team.objects.order_by("name")],
        "groups": permission_groups(),
        "values": {"permissions": NEW_AGENT},
        "backends": [],
    }
    if agent and ldap_auth.is_ldap(agent):
        out["backends"] = [{"id": agent.backend, "name": "LDAP"}]
    elif ldap_auth.directories():
        out["backends"] = [{"id": "ldap", "name": "LDAP"}]
    if agent:
        second = Config.objects.filter(namespace=f"staff.{agent.pk}", key="default_2fa").values_list("value", flat=True).first()
        out["values"] = {
            "id": agent.pk, "firstname": agent.firstname or "", "lastname": agent.lastname or "", "email": agent.email or "",
            "phone": agent.phone or "", "phone_ext": agent.phone_ext or "", "mobile": agent.mobile or "",
            "username": agent.username, "backend": agent.backend or "", "admin": bool(agent.isadmin),
            "locked": not agent.isactive, "assigned_only": bool(agent.assigned_only), "vacation": bool(agent.onvacation),
            "notes": richtext.clean(agent.notes or ""), "department": agent.dept_id, "role": agent.role_id,
            "assign_use_primary_role": "def_assn_role" in (x := _json(agent.extra)) and bool(x["def_assn_role"]),
            "permissions": held(agent), "two_factor": second or None, "self": agent.pk == request_staff.pk,
            "access": [{"id": a.dept_id, "role": a.role_id, "alerts": bool(a.flags & MEMBER_ALERTS)}
                       for a in StaffDeptAccess.objects.filter(staff_id=agent.pk).order_by("dept_id")],
            "teams": [{"id": m.team_id, "alerts": bool(m.flags & MEMBER_ALERTS)}
                      for m in TeamMember.objects.filter(staff_id=agent.pk).order_by("team_id")],
        }
    return out


def _keep_an_administrator(agent_id: int) -> None:
    """Refuse to demote, lock or delete the only active administrator. Locks the administrators until commit."""
    admins = list(Staff.objects.select_for_update().filter(isadmin=True, isactive=True).values_list("pk", flat=True))
    if admins == [agent_id]:
        raise Problem(409, "last-administrator", "Cowardly refusing to remove or lock out the only active administrator")


def _identity(agent: Staff | None, data: dict, fields: dict) -> None:
    pk = agent.pk if agent else None
    for key, label in (("firstname", "First name"), ("lastname", "Last name")):
        if agent is None or key in data:
            value = re.sub(r"<[^>]*>", "", data.get(key) or "").strip()
            if not value:
                raise invalid(key, say('%s required', tr(label)))
            if len(value) > 32:
                raise invalid(key, "Too long")
            fields[key] = value
    if agent is None or "username" in data:
        name = (data.get("username") or "").strip()
        if len(name) < 2 or len(name) > 32:
            raise invalid("username", "Username must have 2 to 32 characters")
        if name.replace(".", "", 1).isdigit() or not re.fullmatch(r"[\w.-]+", name):
            raise invalid("username", "Username contains invalid characters")
        if Staff.objects.filter(username__iexact=name).exclude(pk=pk).exists():
            raise invalid("username", "Username already in use")
        fields["username"] = name
    if agent is None or "email" in data:
        address = (data.get("email") or "").strip()
        try:
            validate_email(address)
        except DjangoValidationError:
            raise invalid("email", "Valid email is required") from None
        if not accepts_mail(address):
            raise invalid("email", "Valid email is required")
        if Email.objects.filter(email__iexact=address).exists():
            raise invalid("email", "Already in use system email")
        if Staff.objects.filter(email__iexact=address).exclude(pk=pk).exists():
            raise invalid("email", "Email already in use by another agent")
        fields["email"] = address
    for key in ("phone", "mobile"):
        if key in data:
            value = (data[key] or "").strip()
            digits = re.sub(r"[()\-.+\s]", "", value)
            if value and not (digits.isdigit() and 7 <= len(digits) <= 16):
                raise invalid(key, "Valid phone number is required")
            fields[key] = format_phone(value) or ""


def check_password(password: str, agent) -> None:
    try:
        validate_password(password, user=agent)
    except DjangoValidationError as exc:
        raise invalid("password", " ".join(exc.messages)) from None


def _person(agent) -> Staff:
    who = Staff(username=agent.username, firstname=agent.firstname, lastname=agent.lastname, email=agent.email)
    who.first_name, who.last_name = agent.firstname, agent.lastname
    return who


def _roles_and_departments(entries: list[dict], primary: int) -> dict[int, dict]:
    wanted = {e["id"]: e for e in entries}
    departments = set(Department.objects.filter(pk__in=wanted).values_list("pk", flat=True))
    roles = set(Role.objects.values_list("pk", flat=True))
    for dept_id, entry in wanted.items():
        if dept_id not in departments:
            raise invalid("access", "Select a valid department")
        if dept_id == primary:
            raise invalid("access", "Agent already has access to this department")
        if entry.get("role") not in roles:
            raise invalid("access", "Select a valid role")
    return wanted


@transaction.atomic
def save(agent: Staff | None, data: dict) -> Staff:
    fields: dict = {}
    _identity(agent, data, fields)
    if agent is None or "department" in data:
        dept = Department.objects.filter(pk=data.get("department") or 0).first()
        if dept is None:
            raise invalid("department", "Department is required")
        if not dept.flags & ACTIVE and (agent is None or agent.dept_id != dept.pk):
            raise invalid("department", "Department selected must be active")
        fields["dept"] = dept
    if agent is None or "role" in data:
        role = Role.objects.filter(pk=data.get("role") or 0).first()
        if role is None:
            raise invalid("role", "Role for primary department is required")
        fields["role"] = role
    primary = fields["dept"].pk if "dept" in fields else agent.dept_id
    if "admin" in data:
        fields["isadmin"] = data["admin"]
    if "locked" in data:
        fields["isactive"] = not data["locked"]
    for key, column in (("assigned_only", "assigned_only"), ("vacation", "onvacation")):
        if key in data:
            fields[column] = data[key]
    if "backend" in data:
        fields["backend"] = data["backend"] or None
    if "notes" in data:
        fields["notes"] = richtext.clean(data["notes"])
    if "permissions" in data:
        fields["permissions"] = _stored(data["permissions"])
    elif agent is None:
        fields["permissions"] = _stored(NEW_AGENT)
    now = timezone.now()
    if agent and (fields.get("isadmin") is False or fields.get("isactive") is False):
        _keep_an_administrator(agent.pk)
    if "assign_use_primary_role" in data:
        extra = _json(agent.extra) if agent else {}
        extra["def_assn_role"] = bool(data["assign_use_primary_role"])
        fields["extra"] = json.dumps(extra)

    if agent is None:
        agent = Staff.objects.create(**{**DEFAULTS, "created": now, "updated": now, **fields})
    else:
        Staff.objects.filter(pk=agent.pk).update(**fields, updated=now)
        agent.refresh_from_db()

    if "department" in data:
        StaffDeptAccess.objects.filter(staff_id=agent.pk, dept_id=primary).delete()
    if "access" in data:
        wanted = _roles_and_departments(data["access"], primary)
        StaffDeptAccess.objects.filter(staff_id=agent.pk).delete()
        for dept_id, entry in wanted.items():
            StaffDeptAccess.objects.create(staff_id=agent.pk, dept_id=dept_id, role_id=entry["role"],
                                           flags=MEMBER_ALERTS if entry.get("alerts") else 0)
    if "teams" in data:
        wanted = {t["id"]: bool(t.get("alerts")) for t in data["teams"]}
        if set(wanted) - set(Team.objects.filter(pk__in=wanted).values_list("pk", flat=True)):
            raise invalid("teams", "No such team")
        TeamMember.objects.filter(staff_id=agent.pk).delete()
        for team_id, alerts in wanted.items():
            TeamMember.objects.create(team_id=team_id, staff_id=agent.pk, flags=MEMBER_ALERTS if alerts else 0)
    return agent


def set_password(agent: Staff, password: str, must_change: bool) -> None:
    if agent.backend not in (None, "", "local"):
        raise Problem(409, "password-update-failed", "Authentication backend does not support password updates")
    check_password(password, _person(agent))
    now = timezone.now()
    with transaction.atomic():
        Staff.objects.filter(pk=agent.pk).update(passwd=hash_new(password), change_passwd=must_change, passwdreset=now,
                                                 updated=now)
        Config.objects.filter(namespace="pwreset", value=str(agent.pk)).delete()


def send_access_mail(agent: Staff, template: str) -> bool:
    """A one-time link to set a password, as Staff::sendResetEmail()."""
    token = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(48))
    try:
        Config.objects.create(namespace="pwreset", key=token, value=str(agent.pk), updated=timezone.now())
    except DatabaseError:
        log.exception("could not store the reset token of agent %s", agent.pk)
        return False
    link = f"{system.base_url()}/scp/pwreset.php?token={token}"
    sent = system.send_template(agent, template, {"token": token, "reset_link": link, "link": link})
    if not sent:
        Config.objects.filter(namespace="pwreset", key=token).delete()
    return sent


def set_active(agent_id: int, active: bool, me: int) -> None:
    agent = find(agent_id)
    with transaction.atomic():
        if not active:
            if agent.pk == me:
                raise Problem(409, "self", "You can not disable/delete yourself - you could be the only admin!")
            _keep_an_administrator(agent.pk)
        Staff.objects.filter(pk=agent.pk).update(isactive=active, updated=timezone.now())


def set_permissions(agent_id: int, permissions: list[str]) -> None:
    Staff.objects.filter(pk=find(agent_id).pk).update(permissions=_stored(permissions), updated=timezone.now())


@transaction.atomic
def move(agent_id: int, department: int, role: int, keep_access: bool) -> None:
    agent = find(agent_id)
    dept = Department.objects.filter(pk=department).first()
    if dept is None or not Role.objects.filter(pk=role).exists():
        raise invalid("department", "Select a valid department and role")
    old, old_role = agent.dept_id, agent.role_id
    if keep_access and old and old != dept.pk and old_role:
        StaffDeptAccess.objects.filter(staff_id=agent.pk, dept_id=old).delete()
        StaffDeptAccess.objects.create(staff_id=agent.pk, dept_id=old, role_id=old_role, flags=MEMBER_ALERTS)
    StaffDeptAccess.objects.filter(staff_id=agent.pk, dept_id=dept.pk).delete()
    Staff.objects.filter(pk=agent.pk).update(dept=dept.pk, role=role, updated=timezone.now())


@transaction.atomic
def delete(agent_id: int, me: int) -> None:
    agent = find(agent_id)
    if agent.pk == me:
        raise Problem(409, "self", "You can not disable/delete yourself - you could be the only admin!")
    _keep_an_administrator(agent.pk)
    Ticket.objects.filter(staff_id=agent.pk).update(staff=None)
    ThreadEntry.objects.filter(staff_id=agent.pk).update(staff=None, poster=full_name(agent))
    TeamMember.objects.filter(staff_id=agent.pk).delete()
    StaffDeptAccess.objects.filter(staff_id=agent.pk).delete()
    Team.objects.filter(lead_id=agent.pk).update(lead=None)
    Department.objects.filter(manager_id=agent.pk).update(manager=None)
    Config.objects.filter(namespace="pwreset", value=str(agent.pk)).delete()
    agent.delete()
