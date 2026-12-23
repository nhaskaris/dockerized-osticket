"""Organisations: the list, profile, settings, members and removal (class.organization.php)."""

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, F
from django.utils import timezone

from osticket.models import Form, Organization, OrganizationCdata, Staff, Team, User

from . import content_i18n, directory
from .directory import has_perm, invalid
from .exports import stamp
from .i18n.current import say
from .problems import Problem
from .users import EDIT as USER_EDIT
from .users import display_name, email_of

CREATE, EDIT, DELETE = "org.create", "org.edit", "org.delete"
COLLAB_ALL, COLLAB_PRIMARY, ASSIGN_MANAGER, SHARE_PRIMARY, SHARE_ALL = 0x1, 0x2, 0x4, 0x8, 0x10
FLAGS = {"collaborate_all": COLLAB_ALL, "collaborate_primary": COLLAB_PRIMARY, "assign_manager": ASSIGN_MANAGER}
SHARING = {"": 0, "primary": SHARE_PRIMARY, "all": SHARE_ALL}
PRIMARY_CONTACT = 0x1  # on user.status
TEAM_ENABLED = 0x1
SORTS = {"name": "name", "users": "user_count", "created": "created", "updated": "updated"}


def form_id() -> int:
    form = Form.objects.filter(type="O").order_by("pk").first()
    if form is None:
        raise Problem(500, "no-form", "The organization form is missing")
    return form.pk


def find(pk: int) -> Organization:
    org = Organization.objects.filter(pk=pk).first()
    if org is None:
        raise Problem(404, "not-found", "Unknown or invalid organization")
    return org


def can(staff) -> dict:
    return {"create": has_perm(staff, CREATE), "edit": has_perm(staff, EDIT), "delete": has_perm(staff, DELETE),
            "add_user": has_perm(staff, USER_EDIT)}


def listed(params):
    ordering = params.get("ordering") or "name"
    key = ordering.lstrip("-")
    if key not in SORTS:
        raise Problem(422, "invalid", say('ordering must be one of %s', ', '.join(SORTS)))
    qs = Organization.objects.all()
    if text := params.get("q", "").strip():
        qs = qs.filter(name__icontains=text)
    counts = dict(User.objects.exclude(org_id=0).values_list("org_id").annotate(n=Count("pk")))
    if key == "users":
        return sorted(qs.order_by("name", "pk"), key=lambda o: counts.get(o.pk, 0), reverse=ordering.startswith("-")), counts
    return qs.order_by(f"-{SORTS[key]}" if ordering.startswith("-") else SORTS[key], "pk"), counts


def row(staff, org: Organization, count: int) -> dict:
    return {"id": org.pk, "name": org.name, "users": count, "created": stamp(org.created, staff),
            "updated": stamp(org.updated, staff)}


def manager_name(key: str | None) -> str:
    if not key or not key[1:].isdigit():
        return ""
    if key[0] == "s" and (agent := Staff.objects.filter(pk=int(key[1:])).first()):
        return " ".join(filter(None, [agent.firstname, agent.lastname]))
    if key[0] == "t" and (team := Team.objects.filter(pk=int(key[1:])).first()):
        return content_i18n.team_name(team)
    return ""


def managers() -> list[dict]:
    """Who can be an account manager: the active agents and teams."""
    agents = [{"key": f"s{a.pk}", "name": " ".join(filter(None, [a.firstname, a.lastname]))}
              for a in Staff.objects.filter(isactive=True, onvacation=False).order_by("firstname", "lastname")]
    teams = [{"key": f"t{t.pk}", "name": content_i18n.team_name(t)} for t in Team.objects.order_by("name") if t.flags & TEAM_ENABLED]
    return agents + teams


def payload(staff, pk: int) -> dict:
    org = find(pk)
    members = User.objects.filter(org_id=org.pk).select_related("default_email").order_by("name", "pk")
    flags = org.status or 0
    return {
        "id": org.pk, "name": org.name, "domain": org.domain or "",
        "manager": org.manager or "", "manager_name": manager_name(org.manager),
        **{key: bool(flags & bit) for key, bit in FLAGS.items()},
        "sharing": "all" if flags & SHARE_ALL else "primary" if flags & SHARE_PRIMARY else "",
        "created": stamp(org.created, staff), "updated": stamp(org.updated, staff),
        "groups": directory.groups("O", org.pk, "O", {"name": org.name}, has_perm(staff, EDIT)),
        "members": [{"id": u.pk, "name": display_name(u), "email": email_of(u), "primary": bool(u.status & PRIMARY_CONTACT)}
                    for u in members],
        "tickets": directory.tickets_of(staff, user__org_id=org.pk),
        "notes": directory.notes_of(staff, f"O{org.pk}"),
        "managers": managers() if has_perm(staff, EDIT) else [],
        "can": can(staff),
    }


def _split(values: dict) -> tuple[str | None, dict]:
    name_ids = {str(f.pk) for f in directory.form_fields(form_id()) if f.name == "name"} | {"name"}
    name = next((values[k] for k in values if str(k) in name_ids), None)
    return name, {k: v for k, v in values.items() if str(k) not in name_ids}


def clean_name(value, current: Organization | None = None) -> str:
    name = str(value or "").strip()
    if not name:
        raise invalid("name", "Name is required")
    if len(name) > 128:
        raise invalid("name", "Name is too long")
    others = Organization.objects.filter(name__iexact=name)
    if current is not None:
        others = others.exclude(pk=current.pk)
    if others.exists():
        raise invalid("name", "Organization with the same name already exists")
    return name


def clean_domain(value) -> str:
    domain = str(value or "").strip()
    if len(domain) > 256:
        raise invalid("domain", "Enter a valid email domain, like domain.com")
    for part in filter(None, (p.strip() for p in domain.split(","))):
        try:
            validate_email(f"t@{part.lstrip('.')}")
        except ValidationError:
            raise invalid("domain", "Enter a valid email domain, like domain.com") from None
    return domain


def clean_manager(value) -> str:
    key = str(value or "")
    if not key:
        return ""
    model = {"s": Staff, "t": Team}.get(key[0])
    if model is None or not key[1:].isdigit() or not model.objects.filter(pk=int(key[1:])).exists():
        raise invalid("manager", "Select an agent or team from the list")
    return key


def _copy(org: Organization, stored: dict) -> None:
    directory.sync_cdata(OrganizationCdata, "org_id", org.pk,
                         {"name": org.name, **directory.cdata_of(OrganizationCdata, stored)})


@transaction.atomic
def add(values: dict) -> Organization:
    name, rest = _split(values)
    name = clean_name(name)
    stored = directory.read_values(form_id(), rest, partial=False)
    now = timezone.now()
    org = Organization.objects.create(name=name, manager="", status=0, domain="", created=now, updated=now)
    directory.add_entry(form_id(), "O", org.pk, stored)
    _copy(org, stored)
    return org


@transaction.atomic
def update(org: Organization, data: dict) -> None:
    name, rest = _split(data.get("values") or {})
    rest, _ = directory.save_added("O", org.pk, rest)
    stored = directory.read_values(form_id(), rest, partial=True)
    if name is not None:
        org.name = clean_name(name, org)
    directory.save_values("O", org.pk, form_id(), stored)
    if "domain" in data:
        org.domain = clean_domain(data["domain"])
    if "manager" in data:
        org.manager = clean_manager(data["manager"])
    flags = org.status or 0
    for key, bit in FLAGS.items():
        if key in data:
            flags = flags | bit if data[key] else flags & ~bit
    if "sharing" in data:
        flags = flags & ~(SHARE_PRIMARY | SHARE_ALL) | SHARING[data["sharing"]]
    org.status = flags
    org.updated = timezone.now()
    org.save()
    if "primary_contacts" in data:
        chosen = set(data["primary_contacts"])
        members = User.objects.filter(org_id=org.pk)
        members.filter(pk__in=chosen).update(status=F("status").bitor(PRIMARY_CONTACT))
        members.exclude(pk__in=chosen).update(status=F("status").bitand(0xFFFFFFFF ^ PRIMARY_CONTACT))
    _copy(org, stored)


def add_member(org: Organization, user_id: int) -> None:
    user = User.objects.filter(pk=user_id).first()
    if user is None:
        raise invalid("user", "Unknown user selected")
    if user.org_id == org.pk:
        raise invalid("user", say('%s already belongs to the organization', user.name))
    user.org = org
    user.status &= ~PRIMARY_CONTACT
    user.updated = timezone.now()
    user.save()


def remove_member(org: Organization, user_id: int) -> None:
    user = User.objects.filter(pk=user_id, org_id=org.pk).first()
    if user is None:
        raise Problem(404, "not-found", "That user is not a member")
    user.org = None
    user.status &= ~PRIMARY_CONTACT
    user.updated = timezone.now()
    user.save()


@transaction.atomic
def delete(org: Organization) -> None:
    User.objects.filter(org_id=org.pk).update(org=None)
    directory.delete_entries("O", org.pk)
    directory.sync_cdata(OrganizationCdata, "org_id", org.pk, None)
    org.delete()
