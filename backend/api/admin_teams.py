"""Teams and roles (class.team.php, class.role.php)."""

import json

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from osticket.models import Role, Staff, StaffDeptAccess, Team, TeamMember, Ticket

from . import richtext
from .admin_common import clean_name, full_name
from .directory import invalid
from .exports import stamp
from .i18n.current import say
from .permissions import _perms
from .problems import Problem

TEAM_ENABLED, TEAM_NO_ALERTS, MEMBER_ALERTS = 0x1, 0x2, 0x1
ROLE_ENABLED = 0x1

# the permissions a role grants in a department; the ones given to an agent directly are not listed here
ROLE_PERMISSIONS = {
    "Tickets": [
        ("ticket.create", "Create", "Ability to open tickets on behalf of users"),
        ("ticket.edit", "Edit", "Ability to edit tickets"),
        ("ticket.assign", "Assign", "Ability to assign tickets to agents or teams"),
        ("ticket.release", "Release", "Ability to release ticket assignment"),
        ("ticket.transfer", "Transfer", "Ability to transfer tickets between departments"),
        ("ticket.refer", "Refer", "Ability to manage ticket referrals"),
        ("ticket.merge", "Merge", "Ability to merge tickets"),
        ("ticket.link", "Link", "Ability to link tickets"),
        ("ticket.reply", "Post Reply", "Ability to post a ticket reply"),
        ("ticket.markanswered", "Mark as Answered", "Ability to mark a ticket as Answered/Unanswered"),
        ("ticket.close", "Close", "Ability to close tickets"),
        ("ticket.delete", "Delete", "Ability to delete tickets"),
        ("thread.edit", "Edit Thread", "Ability to edit thread items of other agents"),
    ],
    "Tasks": [
        ("task.create", "Create", "Ability to create tasks"),
        ("task.edit", "Edit", "Ability to edit tasks"),
        ("task.assign", "Assign", "Ability to assign tasks to agents or teams"),
        ("task.transfer", "Transfer", "Ability to transfer tasks between departments"),
        ("task.reply", "Post Reply", "Ability to post task update"),
        ("task.close", "Close", "Ability to close tasks"),
        ("task.delete", "Delete", "Ability to delete tasks"),
    ],
    "Knowledgebase": [("canned.manage", "Premade", "Ability to add/update/disable/delete canned responses")],
}
KNOWN = [key for group in ROLE_PERMISSIONS.values() for key, _, _ in group]


def permission_groups() -> list[dict]:
    return [{"group": name, "permissions": [{"key": k, "title": t, "description": d} for k, t, d in perms]}
            for name, perms in ROLE_PERMISSIONS.items()]


def find_team(pk: int) -> Team:
    team = Team.objects.filter(pk=pk).first()
    if team is None:
        raise Problem(404, "not-found", "Unknown or invalid team")
    return team


def find_role(pk: int) -> Role:
    role = Role.objects.filter(pk=pk).first()
    if role is None:
        raise Problem(404, "not-found", "Unknown or invalid role")
    return role


# ---- teams ---------------------------------------------------------------------------------------------------

def teams(staff, ordering: str) -> list[dict]:
    keys = {"name": "name", "status": "active", "members": "members", "lead": "lead", "created": "created_at",
            "updated": "updated_at"}
    key = ordering.lstrip("-")
    if key not in keys:
        raise Problem(422, "invalid", say('ordering must be one of %s', ', '.join(keys)))
    counts = dict(TeamMember.objects.values_list("team_id").annotate(n=Count("staff_id")))
    rows = []
    for t in Team.objects.select_related("lead"):
        rows.append({"id": t.pk, "name": t.name, "active": bool(t.flags & TEAM_ENABLED), "members": counts.get(t.pk, 0),
                     "lead": full_name(t.lead) if t.lead else "", "created": stamp(t.created, staff),
                     "updated": stamp(t.updated, staff), "created_at": t.created, "updated_at": t.updated})
    rows.sort(key=lambda r: r[keys[key]].lower() if isinstance(r[keys[key]], str) else r[keys[key]],
              reverse=ordering.startswith("-"))
    return [{k: v for k, v in r.items() if not k.endswith("_at")} for r in rows]


def team_form(pk: int | None) -> dict:
    out: dict = {"agents": [{"id": a.pk, "name": full_name(a)} for a in Staff.objects.order_by("firstname", "lastname")],
                 "values": None}
    if pk:
        t = find_team(pk)
        out["values"] = {
            "id": t.pk, "name": t.name, "enabled": bool(t.flags & TEAM_ENABLED), "lead": t.lead_id or None,
            "alerts": not t.flags & TEAM_NO_ALERTS, "notes": t.notes or "",
            "members": [{"id": m.staff_id, "name": full_name(m.staff), "alerts": bool(m.flags & MEMBER_ALERTS)}
                        for m in TeamMember.objects.filter(team_id=t.pk).select_related("staff")],
        }
    return out


@transaction.atomic
def save_team(team: Team | None, data: dict) -> Team:
    new = team is None
    now = timezone.now()
    if new:
        team = Team(lead=None, flags=TEAM_ENABLED, name="", notes="", created=now)
    if new or "name" in data:
        name = clean_name(data.get("name"), "Team", 125)
        if Team.objects.filter(name__iexact=name).exclude(pk=team.pk).exists():
            raise invalid("name", "Team name already exists")
        team.name = name
    if "enabled" in data:
        team.flags = team.flags | TEAM_ENABLED if data["enabled"] else team.flags & ~TEAM_ENABLED
    if "alerts" in data:
        team.flags = team.flags & ~TEAM_NO_ALERTS if data["alerts"] else team.flags | TEAM_NO_ALERTS
    if "lead" in data:
        lead = data["lead"]
        if lead and not Staff.objects.filter(pk=lead).exists():
            raise invalid("lead", "No such agent")
        team.lead = Staff.objects.get(pk=lead) if lead else None
    if "notes" in data:
        team.notes = richtext.clean(data["notes"])
    team.updated = now
    team.save()
    if "members" in data:
        wanted = {m["id"]: bool(m.get("alerts")) for m in data["members"]}
        if set(wanted) - set(Staff.objects.filter(pk__in=wanted).values_list("pk", flat=True)):
            raise invalid("members", "No such agent")
        TeamMember.objects.filter(team_id=team.pk).delete()
        for staff_id, alerts in wanted.items():
            TeamMember.objects.create(team_id=team.pk, staff_id=staff_id, flags=MEMBER_ALERTS if alerts else 0)
    return team


def set_team_enabled(pk: int, enabled: bool) -> None:
    team = find_team(pk)
    team.flags = team.flags | TEAM_ENABLED if enabled else team.flags & ~TEAM_ENABLED
    team.updated = timezone.now()
    team.save()


@transaction.atomic
def delete_team(pk: int) -> None:
    team = find_team(pk)
    TeamMember.objects.filter(team_id=team.pk).delete()
    Ticket.objects.filter(team_id=team.pk).update(team=None)
    team.delete()


# ---- roles ---------------------------------------------------------------------------------------------------

def role_in_use(pk: int) -> bool:
    return Staff.objects.filter(role_id=pk).exists() or StaffDeptAccess.objects.filter(role_id=pk).exists()


def role_row(staff, role: Role) -> dict:
    return {"id": role.pk, "name": role.name, "active": bool(role.flags & ROLE_ENABLED), "deletable": not role_in_use(role.pk),
            "created": stamp(role.created, staff), "updated": stamp(role.updated, staff)}


def role_form(pk: int | None) -> dict:
    out: dict = {"groups": permission_groups(), "values": None}
    if pk:
        role = find_role(pk)
        held = _perms(role)
        out["values"] = {"id": role.pk, "name": role.name, "notes": role.notes or "",
                         "permissions": [k for k in KNOWN if k in held]}
    return out


@transaction.atomic
def save_role(role: Role | None, data: dict) -> Role:
    new = role is None
    now = timezone.now()
    if new:
        role = Role(flags=ROLE_ENABLED, name="", notes="", permissions="{}", created=now)
    if new or "name" in data:
        name = clean_name(data.get("name"), "Role", 64)
        if Role.objects.filter(name__iexact=name).exclude(pk=role.pk).exists():
            raise invalid("name", "Name already in use")
        role.name = name
    if new or "permissions" in data:
        wanted = set(data.get("permissions") or [])
        if unknown := wanted - set(KNOWN):
            raise invalid("permissions", say('Unknown permission: %s', sorted(unknown)[0]))
        if not wanted:
            raise invalid("permissions", "Must check at least one permission for the role")
        other = _perms(role) - set(KNOWN)
        role.permissions = json.dumps({k: 1 for k in [*(k for k in KNOWN if k in wanted), *sorted(other)]})
    if "notes" in data:
        role.notes = richtext.clean(data["notes"])
    role.updated = now
    role.save()
    return role


def set_role_enabled(pk: int, enabled: bool) -> None:
    role = find_role(pk)
    role.flags = role.flags | ROLE_ENABLED if enabled else role.flags & ~ROLE_ENABLED
    role.updated = timezone.now()
    role.save()


def delete_role(pk: int) -> None:
    role = find_role(pk)
    if role_in_use(role.pk):
        raise Problem(409, "in-use", "Unable to delete the role. It may be in use.")
    role.delete()
