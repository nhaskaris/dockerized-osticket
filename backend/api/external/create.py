"""POST /api/tickets.json or .xml: Ticket::create() for a program (origin "API")."""

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from osticket.models import (
    ApiKey,
    Department,
    FormField,
    HelpTopic,
    Sla,
    Staff,
    Thread,
    ThreadEntry,
    Ticket,
    TicketPriority,
    TicketStatus,
)

from .. import actions, create, files, filters, plugins, webhooks
from .. import permissions as perm
from .. import sla as sla_module
from ..directory import invalid
from ..mail import autoreply
from ..mail.notices import system_actor
from ..portal_open import _guest_user
from ..problems import Problem
from ..users import clean_email, clean_name
from . import auth, payload

SOURCES = {s.lower(): s for s in ("Web", "Email", "Phone", "API", "Other")}
FIELDS = {"alert", "autorespond", "source", "topicId", "attachments", "message", "ip", "priorityId", "duedate", "slaId",
          "staffId", "name", "email", "subject"}


def _number(data: dict, key: str) -> int | None:
    value = data.get(key)
    if value in (None, ""):
        return None
    if not str(value).isdigit():
        raise invalid(key, "Enter a valid number")
    return int(value)


def _due(value):
    if not value:
        return None
    found = parse_datetime(str(value))
    if found is None and (day := parse_date(str(value))):
        found = parse_datetime(f"{day} 23:59:00")
    if found is None:
        raise invalid("duedate", "Invalid date")
    found = found if timezone.is_aware(found) else timezone.make_aware(found)
    if found <= timezone.now():
        raise invalid("duedate", "Due date must be in the future")
    return found


def source(value) -> str:
    if found := SOURCES.get(str(value).strip().lower()):
        return found
    raise invalid("source", "Invalid source")


def _form_fields() -> dict[str, list[FormField]]:
    """The fields of the ticket, user and help topic forms that a request may name."""
    found: dict = {}
    for field in FormField.objects.exclude(name="").exclude(name__in=("name", "email", "subject", "message", "priority")):
        found.setdefault(field.name, []).append(field)
    return found


@transaction.atomic
def create_ticket(key: ApiKey, request) -> Ticket:
    named = _form_fields()
    data = payload.body(request, FIELDS | set(named))
    email = clean_email(str(data.get("email") or ""))
    name = clean_name(str(data.get("name") or ""))
    subject = str(data.get("subject") or "").strip()[:255]
    if not subject:
        raise invalid("subject", "Subject is required")
    text, fmt = payload.message(data.get("message"))
    if not text.strip():
        raise invalid("message", "Message is required")
    sent = payload.attachments(data.get("attachments"))
    origin = source(data.get("source") or "API")
    due = _due(data.get("duedate"))
    given = {str(f.pk): data[n] for n, fields in named.items() if n in data for f in fields}

    topic_id = _number(data, "topicId")
    topic = HelpTopic.objects.filter(pk=topic_id or int(actions.core_config("default_help_topic", 0) or 0)).first()
    if topic_id and (topic is None or not (topic.flags or 0) & create.TOPIC_ACTIVE):
        raise invalid("topicId", "Unknown or invalid help topic")
    default_dept = Department.objects.get(pk=int(actions.core_config("default_dept_id", 1)))
    auth.check_limits(key, (topic.dept_id if topic and topic.dept_id else default_dept.pk), topic.pk if topic else None)

    subject = plugins.check("ticket.before_create", subject=subject, message=text, requester_name=name, requester_email=email,
                            source=origin, topic=topic.topic if topic else "").subject.strip()[:255] or subject
    seen = {"name": name, "email": email, "subject": subject, "body": text.strip()}
    for pk, column in FormField.objects.filter(name__in=("name", "email", "subject"), form__type__in=("U", "T")).values_list("pk", "name"):
        seen[f"field.{pk}"] = seen[column]
    seen |= {f"field.{pk}": str(value) for pk, value in given.items()}
    outcome = filters.evaluate(seen, email, target="API", topic_id=topic.pk if topic else None)
    values = outcome.values
    if values.get("topic"):
        topic = HelpTopic.objects.filter(pk=values["topic"]).first() or topic
    dept = Department.objects.filter(pk=values["department"]).first() if values.get("department") else None
    dept = dept or (topic.dept if topic and topic.dept_id else None) or default_dept

    system = system_actor()
    user = _guest_user(email, name, given)
    limit = int(actions.core_config("max_open_tickets", 0) or 0)
    if limit and Ticket.objects.filter(user=user, status__state="open").count() >= limit:
        raise Problem(403, "too-many-tickets", "You've reached the maximum open tickets allowed.")
    default_status = int(actions.core_config("default_ticket_status_id", 1))
    state = TicketStatus.objects.filter(pk=values.get("status") or (topic.status_id if topic else None) or default_status).first() \
        or TicketStatus.objects.get(pk=default_status)
    priority = TicketPriority.objects.filter(pk=values.get("priority") or _number(data, "priorityId") or 0).first() \
        or (topic.priority if topic and topic.priority_id else None) \
        or TicketPriority.objects.get(pk=int(actions.core_config("default_priority_id", 2)))
    trump = values.get("sla") or _number(data, "slaId") or (topic.sla_id if topic else None)
    plan = (Sla.objects.filter(pk=trump).first() if trump else None) or (dept.sla if dept.sla_id else None) \
        or (topic.sla if topic and topic.sla_id else None) \
        or Sla.objects.filter(pk=int(actions.core_config("default_sla_id", 0) or 0)).first()
    ip = str(data.get("ip") or "")[:64] or auth.client_ip(request)[:64]
    now = timezone.now()
    ticket = Ticket.objects.create(
        number=create.new_number(topic), user=user, user_email=None, status=state, dept=dept, sla=plan, topic=topic, staff=None,
        team=None, email=None, lock=None, flags=0, sort=0, ip_address=ip, source=origin, source_extra=None, isoverdue=False,
        isanswered=False, duedate=due, est_duedate=None, created=now, updated=now, lastupdate=now)
    sla_module.update_est_due_date(ticket)
    thread = Thread.objects.create(object_id=ticket.pk, object_type="T", created=now)
    create.store_forms(ticket, subject, priority, topic, given, now)
    actions.log_event(ticket, system, "created")
    create.add_org_collaborators(ticket, thread, user, system, now)
    first = ThreadEntry.objects.create(
        thread=thread, pid_id=None, staff=None, user=user, type=ThreadEntry.MESSAGE, flags=create.ORIGINAL_MESSAGE,
        poster=user.name[:128], source=origin, title=subject, body=text, format=fmt, ip_address=ip, created=now, updated=now)
    files.attach(first.pk, [files.store(n, content, mime) for n, mime, content in sent])
    thread.lastmessage = now
    thread.save()
    create.log_filter_events(ticket, system, outcome)
    if state.state == "open":
        if (agent := _number(data, "staffId")) and "staff" not in values:
            if Staff.objects.filter(pk=agent).first() is None:
                raise invalid("staffId", "Agent not found")
            values["staff"] = agent
        create._default_assignment(ticket, system, {perm.ASSIGN}, values, topic, user.org)
    respond = bool(data.get("autorespond", True)) and values.get("autorespond", True) and not (topic and topic.noautoresp)
    if values.get("canned") and create._canned_reply(ticket, first, system, values["canned"], ip, mail={} if respond else None):
        respond = False
    ticket = Ticket.objects.get(pk=ticket.pk)
    webhooks.send("ticket.created", ticket, first)
    if respond:
        actions.after_commit(lambda: autoreply.new_ticket(ticket, first, {}))
    if data.get("alert", True):
        actions.notify_staff("new_ticket", ticket, system, first)
    actions.after_commit(lambda: autoreply.filter_emails(outcome, ticket, user.name, email))
    actions.after_commit(lambda: autoreply.check_open_limit(ticket, user, send_notice=respond))
    return ticket
