"""Opening a ticket as an agent (Ticket::open() -> Ticket::create() with the "staff" origin).

Writes what osTicket writes: ticket, thread, the ticket form's entry (subject, priority) with the cdata row, the
entries of the help topic's forms, the "created" event, the first message, the assignment and the first note.
Not done yet: the ticket filters, the organisation's automatic collaborators, the auto-response and agent alerts,
and the business-hours schedule of an SLA plan (the due date follows the plain grace period)."""

import json
import random
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from osticket.models import (
    Department,
    Form,
    FormEntry,
    FormEntryValue,
    FormField,
    HelpTopic,
    HelpTopicForm,
    Sequence,
    Sla,
    Staff,
    StaffDeptAccess,
    Thread,
    ThreadEntry,
    Ticket,
    TicketCdata,
    TicketPriority,
    TicketStatus,
    User,
    UserEmail,
)

from . import actions, files, locks, richtext
from . import permissions as perm
from .actions import core_config, log_event
from .fields import AGENT_REQUIRED, AGENT_VIEW, EXT_STORED, KINDS, _choices
from .permissions import _perms, ticket_permissions
from .problems import Problem

ORIGINAL_MESSAGE = 0x1
TOPIC_ACTIVE = 0x2
TOPIC_CUSTOM_NUMBERS = 0x1
USER_FORM_ID = 1  # the "Contact Information" form every user has an entry of


def _fail(field: str, message: str) -> Problem:
    return Problem(422, "invalid", message, errors={field: [message]})


def can_create(staff: Staff, dept: Department | None = None) -> bool:
    """Staff::hasPerm(Ticket::PERM_CREATE, false), or the role in the chosen department."""
    roles = {staff.dept_id: staff.role}
    for access in StaffDeptAccess.objects.filter(staff_id=staff.pk).select_related("role"):
        roles[access.dept_id] = access.role
    if dept is not None and dept.pk in roles:
        return perm.CREATE in _perms(roles[dept.pk])
    return any(perm.CREATE in _perms(r) for r in roles.values())


def all_role_perms(staff: Staff) -> list[set[str]]:
    roles = [staff.role] + [a.role for a in StaffDeptAccess.objects.filter(staff_id=staff.pk).select_related("role")]
    return [_perms(r) for r in roles]


def _staff_perm(staff: Staff, key: str) -> bool:
    try:
        return bool(json.loads(staff.permissions or "{}").get(key)) or bool(staff.isadmin)
    except ValueError:
        return bool(staff.isadmin)


def new_number(topic: HelpTopic | None) -> str:
    """Sequence::next() with the format of the help topic or of the help desk; random digits without a sequence."""
    custom = bool(topic and (topic.flags or 0) & TOPIC_CUSTOM_NUMBERS)
    seq_id = topic.sequence_id if custom and topic else int(core_config("ticket_sequence_id", 0) or 0)
    fmt = (topic.number_format if custom and topic and topic.number_format else core_config("ticket_number_format", "######")) or "######"
    slots = fmt.count("#") or 6
    for _ in range(100):
        if seq_id and (seq := Sequence.objects.select_for_update().filter(pk=seq_id).first()):
            value, seq.next = seq.next, seq.next + (seq.increment or 1)
            seq.updated = timezone.now()
            seq.save()
            number = str(value).rjust(slots, seq.padding or "0")
        else:
            digits = max(6, slots)
            number = str(random.SystemRandom().randrange(10 ** (digits - 1), 10 ** digits))
        formatted = _apply_format(fmt, number)
        if not Ticket.objects.filter(number=formatted).exists():
            return formatted
    raise Problem(500, "number", "Could not find a free ticket number")


def _apply_format(fmt: str, number: str) -> str:
    out, i = [], 0
    for ch in fmt:
        if ch == "#":
            if i < len(number):
                out.append(number[i])
                i += 1
        else:
            out.append(ch)
    return "".join(out) + number[i:]


def find_or_create_user(staff: Staff, uid: int | None, name: str, email: str) -> User:
    if uid:
        if user := User.objects.filter(pk=uid).first():
            return user
        raise _fail("user", "Unknown user selected")
    email = email.strip().lower()
    if "@" not in email or " " in email or len(email) > 255:
        raise _fail("email", "Valid email address is required")
    if not name.strip():
        raise _fail("name", "Name is required")
    if existing := UserEmail.objects.filter(address__iexact=email).select_related("user").first():
        return existing.user
    if not _staff_perm(staff, "user.create"):
        raise _fail("user", "You do not have permission to create users.")
    now = timezone.now()
    user = User.objects.create(org=None, default_email=None, status=0, name=name.strip()[:128], created=now, updated=now)
    mail = UserEmail.objects.create(user=user, flags=0, address=email)
    user.default_email = mail
    user.save()
    entry = FormEntry.objects.create(form_id=USER_FORM_ID, object_id=user.pk, object_type="U", sort=1, created=now, updated=now)
    for field in FormField.objects.filter(form=USER_FORM_ID).exclude(name__in=("email", "name")):
        FormEntryValue.objects.create(entry=entry, field=field, value=None, value_id=None)
    return user


def topic_forms(topic: HelpTopic) -> list[Form]:
    ids = HelpTopicForm.objects.filter(topic=topic).order_by("sort").values_list("form_id", flat=True)
    return [f for f in (Form.objects.filter(pk=i).first() for i in ids) if f and f.type != "T"]


def _form_values(form: Form, given: dict) -> list[tuple[FormField, str]]:
    out = []
    for field in FormField.objects.filter(form=form).order_by("sort", "pk"):
        flags = field.flags or 0
        kind = KINDS.get(field.type)
        if not flags & AGENT_VIEW or flags & EXT_STORED or field.type in ("thread", "file") or kind is None:
            continue
        raw = given.get(str(field.pk))
        if kind == "bool":
            text = "1" if raw in (True, 1, "1", "true") else "0"
        else:
            text = "" if raw is None else str(raw).strip()
            if kind == "choice" and text and text not in {c["key"] for c in _choices(field)}:
                raise _fail(f"field-{field.pk}", f"{field.label}: Invalid selection")
        if flags & AGENT_REQUIRED and field.name not in ("subject", "priority") and not text:
            raise _fail(f"field-{field.pk}", f"{field.label} is required")
        out.append((field, text))
    return out


@transaction.atomic
def create(staff: Staff, data: dict, ip: str) -> Ticket:
    topic = HelpTopic.objects.filter(pk=data["topic"]).first()
    if topic is None or not (topic.flags or 0) & TOPIC_ACTIVE:
        raise _fail("topic", "Help topic selection is required")
    dept = Department.objects.filter(pk=data["department"]).first() if data.get("department") else None
    if data.get("department") and dept is None:
        raise _fail("department", "Department selection is required")
    if not can_create(staff, dept):
        raise Problem(403, "forbidden", "You do not have permission to create tickets")
    if data["source"] not in dict(Ticket.SOURCES):
        raise _fail("source", f"Invalid source given - {data['source']}")
    user = find_or_create_user(staff, data.get("user"), data.get("name", ""), data.get("email", ""))
    subject = data["subject"].strip()
    if not subject:
        raise _fail("subject", "Issue Summary is required")
    fmt = "html" if data.get("html") else "text"
    message = richtext.clean(data["html"]) if fmt == "html" else actions.plain_body(data.get("text", ""))
    if richtext.is_blank(message) if fmt == "html" else not data.get("text", "").strip():
        raise _fail("message", "Message cannot be empty")
    due = data.get("duedate")
    if due and due <= timezone.now():
        raise _fail("duedate", "Due date must be in the future")

    now = timezone.now()
    dept = dept or (topic.dept if topic.dept_id else None) or Department.objects.get(pk=int(core_config("default_dept_id", 1)))
    status = (topic.status if topic.status_id else None) or TicketStatus.objects.get(pk=int(core_config("default_ticket_status_id", 1)))
    priority = None
    if data.get("priority"):
        priority = TicketPriority.objects.filter(pk=data["priority"]).first()
        if priority is None:
            raise _fail("priority", "Invalid selection")
    priority = priority or (topic.priority if topic.priority_id else None) or TicketPriority.objects.get(pk=int(core_config("default_priority_id", 2)))
    sla = (dept.sla if dept.sla_id else None) or (topic.sla if topic.sla_id else None) \
        or Sla.objects.filter(pk=int(core_config("default_sla_id", 0) or 0)).first()

    given = {str(k): v for k, v in (data.get("fields") or {}).items()}
    extra_forms = [(form, _form_values(form, given)) for form in topic_forms(topic)]
    ticket_form = Form.objects.filter(type="T").order_by("pk").first()
    head_values = _form_values(ticket_form, given) if ticket_form else []
    uploads = files.by_tokens(data.get("attachments") or [])

    ticket = Ticket.objects.create(
        number=new_number(topic), user=user, user_email=None, status=status, dept=dept, sla=sla, topic=topic, staff=None,
        team=None, email=None, lock=None, flags=0, sort=0, ip_address=ip[:64], source=data["source"], source_extra=None,
        isoverdue=False, isanswered=False, duedate=due, est_duedate=None, created=now, updated=now, lastupdate=now)
    if sla and not sla.schedule_id:
        ticket.est_duedate = now + timedelta(hours=sla.grace_period)
        ticket.save()
    thread = Thread.objects.create(object_id=ticket.pk, object_type="T", created=now)

    if ticket_form:
        entry = FormEntry.objects.create(form=ticket_form, object_id=ticket.pk, object_type="T", sort=1, created=now, updated=now)
        for field in FormField.objects.filter(form=ticket_form).order_by("sort", "pk"):
            if field.name == "subject":
                FormEntryValue.objects.create(entry=entry, field=field, value=subject)
            elif field.name == "priority":
                FormEntryValue.objects.create(entry=entry, field=field, value=priority.priority_desc, value_id=priority.pk)
        for field, text in head_values:
            if field.name not in ("subject", "priority"):
                FormEntryValue.objects.create(entry=entry, field=field, value=text)
    TicketCdata.objects.create(ticket=ticket, subject=subject, priority=str(priority.pk))
    for index, (form, values) in enumerate(extra_forms, start=2):
        entry = FormEntry.objects.create(form=form, object_id=ticket.pk, object_type="T", sort=index, created=now, updated=now)
        for field, text in values:
            FormEntryValue.objects.create(entry=entry, field=field, value=text)

    log_event(ticket, staff, "created")
    first = ThreadEntry.objects.create(
        thread=thread, pid_id=None, staff=None, user=user, type=ThreadEntry.MESSAGE, flags=ORIGINAL_MESSAGE, poster=user.name,
        source=data["source"], title=subject[:255], body=message, format=fmt, ip_address=ip[:64], created=now, updated=now)
    files.attach(first.pk, uploads)
    thread.lastmessage = now
    thread.save()

    permissions = ticket_permissions(staff, ticket)
    assignee = data.get("assignee")
    if assignee and status.state == "open":
        if not any(perm.ASSIGN in p for p in all_role_perms(staff)):
            raise _fail("assignee", "Action Denied. You are not allowed to assign/reassign tickets.")
        permissions = permissions | {perm.ASSIGN}
        actions.assign(ticket, "staff" if "staff" in assignee else "team", assignee.get("staff") or assignee.get("team"), staff,
                       permissions)
    if (note := (data.get("note") or "").strip()):
        actions.post_entry(ticket, "note", note, "New Ticket", None, staff, permissions, ip)
    locks.release(ticket, staff)
    return Ticket.objects.get(pk=ticket.pk)
