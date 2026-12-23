"""End users: the directory, profile, account, import and removal (User / UserAccount in class.user.php)."""

import csv
import io
import secrets
import string
from types import SimpleNamespace

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from osticket.models import (
    Config,
    FormEntryValue,
    Organization,
    Ticket,
    User,
    UserAccount,
    UserCdata,
    UserEmail,
)

from . import actions, directory, ldap_auth
from .create import USER_FORM_ID, org_for_domain
from .directory import has_perm, invalid, require
from .exports import stamp
from .i18n.current import say
from .mail import system
from .mail.domain import accepts_mail
from .passwords import hash_new
from .permissions import DELETE as TICKET_DELETE
from .permissions import ticket_permissions
from .problems import Problem

DIRECTORY, CREATE, EDIT, DELETE, MANAGE = "user.dir", "user.create", "user.edit", "user.delete", "user.manage"
CONFIRMED, LOCKED, REQUIRE_RESET, FORBID_RESET = 0x1, 0x2, 0x4, 0x8
MAX_IMPORT = 2000

SORTS = {"name": "name", "email": "default_email__address", "status": "accounts__status", "created": "created",
         "updated": "updated"}


def find(pk: int) -> User:
    user = User.objects.filter(pk=pk).select_related("default_email", "org").first()
    if user is None:
        raise Problem(404, "not-found", "Unknown or invalid end user")
    return user


def email_of(user: User) -> str:
    return user.default_email.address if user.default_email else ""


def display_name(user: User) -> str:
    return user.name or email_of(user).split("@")[0]


def account_of(user: User) -> UserAccount | None:
    return UserAccount.objects.filter(user=user).first()


def status_label(account: UserAccount | None) -> str:
    if account is None:
        return "Guest"
    if account.status & LOCKED:
        return "Locked (Administrative)"
    if not account.status & CONFIRMED:
        return "Locked (Pending Activation)"
    return "Active (Registered)"


def registration_open() -> bool:
    return (Config.objects.filter(namespace="core", key="client_registration").values_list("value", flat=True).first()
            or "") != "disabled"


def can(staff) -> dict:
    return {"create": has_perm(staff, CREATE), "edit": has_perm(staff, EDIT), "manage": has_perm(staff, MANAGE),
            "delete": has_perm(staff, DELETE), "registration": registration_open()}


def search(text: str):
    users = User.objects.all()
    if text := text.strip():
        phones = FormEntryValue.objects.filter(entry__object_type="U", field__name="phone", value__icontains=text)
        matches = (Q(name__icontains=text) | Q(emails__address__icontains=text) | Q(org__name__icontains=text)
                   | Q(pk__in=phones.values("entry__object_id")))
        users = users.filter(pk__in=User.objects.filter(matches).values("pk"))
    return users


def listed(params):
    ordering = params.get("ordering") or "name"
    key = ordering.lstrip("-")
    if key not in SORTS:
        raise Problem(422, "invalid", say('ordering must be one of %s', ', '.join(SORTS)))
    column = SORTS[key]
    return (search(params.get("q", "")).select_related("default_email", "org")
            .order_by(f"-{column}" if ordering.startswith("-") else column, "pk"))


def rows(staff, page: list[User]) -> list[dict]:
    ids = [u.pk for u in page]
    accounts = {a.user_id: a for a in UserAccount.objects.filter(user_id__in=ids)}
    tickets = dict(Ticket.objects.filter(user_id__in=ids).values_list("user_id").annotate(n=Count("pk")))
    out = []
    for user in page:
        account = accounts.get(user.pk)
        out.append({"id": user.pk, "name": display_name(user), "email": email_of(user),
                    "organization": user.org.name if user.org else "", "status": status_label(account),
                    "locked": bool(account and account.status & LOCKED), "registered": account is not None,
                    "tickets": tickets.get(user.pk, 0), "created": stamp(user.created, staff),
                    "updated": stamp(user.updated, staff)})
    return out


def payload(staff, pk: int) -> dict:
    user = find(pk)
    account = account_of(user)
    return {
        "id": user.pk, "name": display_name(user), "email": email_of(user),
        "organization": {"id": user.org.pk, "name": user.org.name} if user.org else None,
        "status": status_label(account), "created": stamp(user.created, staff), "updated": stamp(user.updated, staff),
        "groups": directory.groups("U", user.pk, "U", {"name": user.name, "email": email_of(user)}, has_perm(staff, EDIT)),
        "account": {"username": account.username or "", "confirmed": bool(account.status & CONFIRMED),
                    "locked": bool(account.status & LOCKED), "password_reset": bool(account.status & REQUIRE_RESET),
                    "password_change_forbidden": bool(account.status & FORBID_RESET)} if account else None,
        "tickets": directory.tickets_of(staff, user_id=user.pk),
        "notes": directory.notes_of(staff, f"U{user.pk}"),
        "can": can(staff),
    }


def clean_email(value) -> str:
    email = str(value or "").strip()
    try:
        validate_email(email)
    except ValidationError:
        raise invalid("email", "Valid email address is required") from None
    if len(email) > 255 or not accepts_mail(email):
        raise invalid("email", "Valid email address is required")
    return email


def clean_name(value) -> str:
    """User::save(): "Last, First" is turned round, and an address used as a name becomes its mailbox in title case."""
    name = str(value or "").strip()
    parts = [p.strip() for p in name.split(",")]
    if len(parts) == 2:
        name = f"{parts[1]} {parts[0]}".strip()
    elif len(parts) == 3:
        name = f"{parts[1]} {parts[0]} {parts[2]}".strip()
    if "@" in name and " " not in name:
        name = name.split("@")[0].replace(".", " ").title()
    if not name:
        raise invalid("name", "Name is required")
    return name[:128]


def _split(values: dict) -> tuple[dict, dict]:
    """Name and e-mail may arrive under their field ids as well."""
    own_ids = {str(f.pk): f.name for f in directory.form_fields(USER_FORM_ID) if f.name in ("name", "email")}
    own, rest = {}, {}
    for key, value in values.items():
        name = own_ids.get(str(key), str(key))
        (own if name in ("name", "email") else rest)[name if name in ("name", "email") else key] = value
    return own, rest


@transaction.atomic
def add(name, email, values: dict, *, partial: bool = False) -> User:
    email = clean_email(email)
    if UserEmail.objects.filter(address__iexact=email).exists():
        raise invalid("email", "Email is assigned to another user")
    name = clean_name(name)
    stored = directory.read_values(USER_FORM_ID, values, partial=partial)
    now = timezone.now()
    user = User.objects.create(org=org_for_domain(email), default_email=None, status=0, name=name, created=now, updated=now)
    user.default_email = UserEmail.objects.create(user=user, flags=0, address=email)
    user.save()
    directory.add_entry(USER_FORM_ID, "U", user.pk, stored)
    _copy(user, stored)
    return user


def from_directory(text: str) -> dict:
    people = ldap_auth.people(text) if len(text) >= 3 else []
    known = {a.lower() for a in UserEmail.objects.filter(address__in=[p["email"] for p in people]).values_list("address", flat=True)}
    return {"available": bool(ldap_auth.directories(staff_only=False)),
            "results": [p | {"exists": p["email"].lower() in known} for p in people]}


@transaction.atomic
def import_from_directory(email: str) -> User:
    """Create the user the directory has under this address; its name and phone are taken from there."""
    found = next((p for p in ldap_auth.people(email, exact=True) if p["email"].lower() == email.lower()), None)
    if found is None:
        raise invalid("email", "Unable to find user in directory")
    phone = next((f for f in directory.form_fields(USER_FORM_ID) if f.name == "phone" and directory.editable(f)), None)
    values = {str(phone.pk): found["phone"]} if phone and found["phone"] else {}
    return add(found["name"] or found["email"], found["email"], values, partial=True)


def _copy(user: User, stored: dict) -> None:
    directory.sync_cdata(UserCdata, "user_id", user.pk,
                         {"name": user.name, "email": email_of(user), **directory.cdata_of(UserCdata, stored)})


@transaction.atomic
def update(user: User, values: dict) -> None:
    own, rest = _split(values)
    rest, changed = directory.save_added("U", user.pk, rest)
    stored = directory.read_values(USER_FORM_ID, rest, partial=True)
    if "email" in own:
        email = clean_email(own["email"])
        if email != email_of(user):
            if UserEmail.objects.filter(address__iexact=email).exclude(user=user).exists():
                raise invalid("email", "Email is assigned to another user")
            if user.default_email is None:
                user.default_email = UserEmail.objects.create(user=user, flags=0, address=email)
            else:
                user.default_email.address = email
                user.default_email.save()
            changed = True
    if "name" in own:
        name = clean_name(own["name"])
        changed = changed or name != user.name
        user.name = name
    changed = directory.save_values("U", user.pk, USER_FORM_ID, stored) or changed
    if changed:
        user.updated = timezone.now()
        user.save()
        _copy(user, stored)


def set_organization(user: User, org: Organization | None) -> None:
    user.org = org
    user.updated = timezone.now()
    user.save()


# ---- the account ---------------------------------------------------------------------------------------------

def _need_account(user: User) -> UserAccount:
    account = account_of(user)
    if account is None:
        raise Problem(422, "invalid", "Unknown or invalid end user account")
    return account


def send_access_link(user: User, account: UserAccount, template: str) -> None:
    """UserAccount::sendUnlockEmail(): a one-time link to client pwreset.php, remembered in the `pwreset` config."""
    token = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(48))
    Config.objects.create(namespace="pwreset", key=token, value=f"c{user.pk}", updated=timezone.now())
    link = f"{system.base_url()}/pwreset.php?token={token}"
    recipient = SimpleNamespace(pk=user.pk, name=display_name(user), email=email_of(user))
    if not system.send_to_user(recipient, template, {"token": token, "reset_link": link, "link": link}):
        Config.objects.filter(namespace="pwreset", key=token).delete()
        raise Problem(503, "unavailable", "Unable to send the email. Please try again!")


def register(user: User) -> None:
    """Create the account and send the activation link, as the agent's "Register" does."""
    if account_of(user) is not None:
        raise Problem(422, "invalid", "This user already has an account")
    if not registration_open():
        raise Problem(422, "invalid", "Registration is disabled")
    account = UserAccount.objects.create(user=user, status=0, registered=timezone.now())
    send_access_link(user, account, "registration-client")


def send_activation(user: User) -> None:
    account = _need_account(user)
    if account.status & CONFIRMED:
        raise Problem(422, "invalid", "The account is already activated")
    send_access_link(user, account, "registration-client")


def send_reset(user: User) -> None:
    send_access_link(user, _need_account(user), "pwreset-client")


def set_locked(user: User, locked: bool) -> None:
    account = _need_account(user)
    account.status = account.status | LOCKED if locked else account.status & ~LOCKED
    account.save()


@transaction.atomic
def update_account(user: User, data: dict) -> None:
    account = _need_account(user)
    username = str(data.get("username", account.username or "") or "").strip()
    if "@" in username:
        raise invalid("username", "Users can always sign in with their email address")
    if username and UserAccount.objects.filter(username__iexact=username).exclude(pk=account.pk).exists():
        raise invalid("username", "Username is already in use")
    account.username = username or None
    for key, flag in (("locked", LOCKED), ("password_reset", REQUIRE_RESET), ("password_change_forbidden", FORBID_RESET)):
        if key in data:
            account.status = account.status | flag if data[key] else account.status & ~flag
    if password := data.get("password"):
        who = SimpleNamespace(username=username, first_name=user.name, last_name="", email=email_of(user))
        try:
            validate_password(password, user=who)
        except ValidationError as exc:
            raise invalid("password", " ".join(exc.messages)) from None
        account.passwd = hash_new(password)
        account.status |= CONFIRMED
    account.save()


# ---- removal -------------------------------------------------------------------------------------------------

@transaction.atomic
def delete(user: User, staff, *, delete_tickets: bool) -> None:
    require(staff, DELETE)
    tickets = list(Ticket.objects.filter(user_id=user.pk).select_related("status", "dept"))
    if tickets:
        if not delete_tickets:
            raise Problem(409, "has-tickets", "A user with tickets can not be deleted", tickets=len(tickets))
        for ticket in tickets:
            permissions = ticket_permissions(staff, ticket)
            if TICKET_DELETE not in permissions:
                raise Problem(403, "forbidden", "You do not have permission to delete a user with tickets!")
            actions.delete_ticket(ticket, staff, permissions)
    UserAccount.objects.filter(user=user).delete()
    Config.objects.filter(namespace="pwreset", value=f"c{user.pk}").delete()
    UserEmail.objects.filter(user=user).delete()
    directory.delete_entries("U", user.pk)
    directory.sync_cdata(UserCdata, "user_id", user.pk, None)
    user.delete()


# ---- import --------------------------------------------------------------------------------------------------

def parse_rows(text: str) -> list[dict]:
    """CsvImporter: a header naming fields by variable or label, or no header and one column per field of the form."""
    lines = [row for row in csv.reader(io.StringIO(text.lstrip("﻿")), skipinitialspace=True) if any(c.strip() for c in row)]
    if not lines:
        raise invalid("text", "Whoops. Perhaps you meant to send some CSV records")
    named = [f for f in directory.form_fields(USER_FORM_ID) if f.name]
    labels = {key.lower(): f.name for f in named for key in (f.name, f.label)}
    header = [labels.get(cell.strip().lower()) for cell in lines[0]]
    if all(header):
        lines = lines[1:]
    elif len(lines[0]) == len(named):
        header = [f.name for f in named]
    else:
        unknown = next(c for c, h in zip(lines[0], header, strict=True) if not h)
        raise invalid("text", say('%s: Unable to map header to the object field', unknown.strip()))
    if len(lines) > MAX_IMPORT:
        raise invalid("text", say('Import at most %s users at a time', MAX_IMPORT))
    return [dict(zip(header, (c.strip() for c in row), strict=False)) for row in lines]


@transaction.atomic
def import_text(staff, text: str) -> int:
    """All rows or none; existing addresses are updated, which needs the edit permission."""
    require(staff, CREATE)
    count = 0
    for number, row in enumerate(parse_rows(text), start=1):
        try:
            if not row.get("email") or not row.get("name"):
                raise invalid("text", "Both `name` and `email` fields are required")
            values = {k: v for k, v in row.items() if k not in ("name", "email") and v}
            existing = UserEmail.objects.filter(address__iexact=row["email"]).select_related("user").first()
            if existing:
                require(staff, EDIT)
                update(find(existing.user_id), {"name": row["name"], **values})
            else:
                add(row["name"], row["email"], values, partial=True)
        except Problem as exc:
            raise Problem(exc.status_code, exc.code, say('Row %s: %s', number, exc.detail), row=number) from None
        count += 1
    return count
