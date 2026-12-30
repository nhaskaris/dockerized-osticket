import json
import random

from django.db import transaction
from django.utils import timezone

from osticket.models import (
    CannedResponse,
    Department,
    Form,
    FormEntry,
    FormEntryValue,
    FormField,
    HelpTopic,
    HelpTopicForm,
    Organization,
    Sequence,
    Sla,
    Staff,
    StaffDeptAccess,
    Thread,
    ThreadCollaborator,
    ThreadEntry,
    Ticket,
    TicketCdata,
    TicketPriority,
    TicketStatus,
    User,
    UserEmail,
)

from . import actions, field_files, files, filters, from_entry, kb_files, plugins, richtext, webhooks
from . import permissions as perm
from . import sla as sla_module
from .actions import core_config, log_event
from .fields import (
    AGENT_REQUIRED,
    AGENT_VIEW,
    CLIENT_EDIT,
    CLIENT_REQUIRED,
    CLIENT_VIEW,
    EXT_STORED,
    KINDS,
    _choices,
)
from .hooks import after_commit
from .i18n.current import say
from .mail import autoreply, notices
from .mail.render import NameValue, render
from .permissions import _perms, ticket_permissions
from .problems import Problem

ORIGINAL_MESSAGE = 0x1
ORG_COLLAB_MEMBERS, ORG_COLLAB_PRIMARY, ORG_ASSIGN_MANAGER = 0x1, 0x2, 0x4
ORG_COLLAB_ANY = ORG_COLLAB_MEMBERS | ORG_COLLAB_PRIMARY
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
    custom = bool(topic and (topic.flags or 0) & TOPIC_CUSTOM_NUMBERS)
    seq_id = topic.sequence_id if custom and topic else int(core_config("ticket_sequence_id", 0) or 0)
    fmt = (topic.number_format if custom and topic and topic.number_format else core_config("ticket_number_format", "######")) or "######"
    return next_number(seq_id, fmt, lambda number: Ticket.objects.filter(number=number).exists())


def next_number(seq_id: int, fmt: str, taken) -> str:
    """Sequence::next(): the sequence when there is one, else a random number, in the given format."""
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
        if not taken(formatted):
            return formatted
    raise Problem(500, "number", "Could not find a free number")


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
    user = User.objects.create(org=org_for_domain(email), default_email=None, status=0, name=name.strip()[:128], created=now, updated=now)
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


def disabled_fields(topic: HelpTopic) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for link in HelpTopicForm.objects.filter(topic=topic):
        try:
            ids = json.loads(link.extra or "{}").get("disable") or []
        except (ValueError, AttributeError):
            ids = []
        out[link.form_id] = [int(i) for i in ids]
    return out


def org_for_domain(email: str) -> Organization | None:
    """Organization::forDomain(): "example.org", or ".example.org" for every sub-domain."""
    domain = email.rpartition("@")[2].lower()
    if not domain:
        return None
    for org in Organization.objects.exclude(domain=""):
        for mapped in (d.strip().lower() for d in org.domain.split(",")):
            if mapped and ((mapped.startswith(".") and domain.endswith(mapped)) or domain == mapped):
                return org
    return None


def _form_values(form: Form, given: dict, off: tuple | list = (), *, client: bool = False) -> list[tuple[FormField, str]]:
    """With `client`, only what an end user may fill in, and their required fields."""
    view = CLIENT_VIEW | CLIENT_EDIT if client else AGENT_VIEW
    needed = CLIENT_REQUIRED if client else AGENT_REQUIRED
    out = []
    for field in FormField.objects.filter(form=form).order_by("sort", "pk"):
        flags = field.flags or 0
        kind = KINDS.get(field.type)
        if flags & view != view or flags & EXT_STORED or field.pk in off or (kind is None and field.type != "files"):
            continue
        raw = given.get(str(field.pk))
        if field.type == "files":
            chosen = field_files.choose(field, raw, tokens=not client)  # an end user only sends files
            if flags & needed and not chosen:
                raise _fail(f"field-{field.pk}", say('%s is required', field.label))
            out.append((field, chosen))
            continue
        if kind == "bool":
            text = "1" if raw in (True, 1, "1", "true") else "0"
        elif kind == "choice" and field.name not in ("subject", "priority"):
            chosen = raw if isinstance(raw, list) else [str(raw).strip()] if raw not in (None, "") else []
            known = {c["key"]: c["name"] for c in _choices(field)}
            if any(str(v) not in known for v in chosen):
                raise _fail(f"field-{field.pk}", say('%s: Invalid selection', field.label))
            text = json.dumps({str(v): known[str(v)] for v in chosen}) if chosen else ""
        else:
            text = "" if raw is None else str(raw).strip()
        if flags & needed and field.name not in ("subject", "priority") and not text:
            raise _fail(f"field-{field.pk}", say('%s is required', field.label))
        out.append((field, text))
    return out


def _store_value(entry: FormEntry, field: FormField, value) -> None:
    if field.type == "files":
        field_files.write(entry, field, value)
    else:
        FormEntryValue.objects.create(entry=entry, field=field, value=value)


def store_forms(ticket: Ticket, subject: str, priority: TicketPriority, topic: HelpTopic | None, given: dict, now,
                *, client: bool = False) -> None:
    ticket_form = Form.objects.filter(type="T").order_by("pk").first()
    off = disabled_fields(topic) if topic else {}
    if ticket_form:
        entry = FormEntry.objects.create(
            form=ticket_form, object_id=ticket.pk, object_type="T", sort=1, created=now, updated=now,
            extra=json.dumps({"disable": off.get(ticket_form.pk, [])}, separators=(",", ":")))
        for field in FormField.objects.filter(form=ticket_form).order_by("sort", "pk"):
            if field.name == "subject":
                FormEntryValue.objects.create(entry=entry, field=field, value=subject)
            elif field.name == "priority":
                FormEntryValue.objects.create(entry=entry, field=field, value=priority.priority_desc, value_id=priority.pk)
        for field, text in _form_values(ticket_form, given, off.get(ticket_form.pk, ()), client=client):
            if field.name not in ("subject", "priority"):
                _store_value(entry, field, text)
    TicketCdata.objects.create(ticket=ticket, subject=subject, priority=str(priority.pk))
    for index, form in enumerate(topic_forms(topic) if topic else [], start=2):
        disabled = off.get(form.pk, [])
        entry = FormEntry.objects.create(form=form, object_id=ticket.pk, object_type="T", sort=index, created=now, updated=now,
                                         extra=json.dumps({"disable": disabled}, separators=(",", ":")))
        for field, text in _form_values(form, given, disabled, client=client):
            _store_value(entry, field, text)


def add_org_collaborators(ticket: Ticket, thread: Thread, user: User, staff: Staff, now) -> None:
    organisation = user.org
    if not (organisation and organisation.status & ORG_COLLAB_ANY):
        return
    added = False
    for member in User.objects.filter(org=organisation).exclude(pk=ticket.user_id):
        primary = bool(member.status & 1)
        if organisation.status & ORG_COLLAB_MEMBERS or (organisation.status & ORG_COLLAB_PRIMARY and primary):
            ThreadCollaborator.objects.create(thread=thread, user=member, flags=3, role="M", created=now, updated=now)
            added = True
    if added:
        log_event(ticket, staff, "collab", {"org": organisation.pk})


def log_filter_events(ticket: Ticket, staff: Staff, outcome) -> None:
    for filter_row, actions_list in outcome.matched:
        for action in actions_list:
            note = filters.describe(action, filter_row.name)
            if note:
                log_event(ticket, staff, "edited", note, username="Ticket Filter")
        if filter_row.stop_onmatch:
            break


def create(staff: Staff, data: dict, ip: str) -> Ticket:
    with transaction.atomic(), webhooks.held():
        ticket = _create(staff, data, ip)
        webhooks.send("ticket.created", ticket, ticket.first_message)
        actions.notify_staff("new_ticket", ticket, staff, ticket.first_message)
    return ticket


def _create(staff: Staff, data: dict, ip: str) -> Ticket:
    topic = HelpTopic.objects.filter(pk=data["topic"]).first()
    if topic is None or not (topic.flags or 0) & TOPIC_ACTIVE:
        raise _fail("topic", "Help topic selection is required")
    dept = Department.objects.filter(pk=data["department"]).first() if data.get("department") else None
    if data.get("department") and dept is None:
        raise _fail("department", "Department selection is required")
    if not can_create(staff, dept):
        raise Problem(403, "forbidden", "You do not have permission to create tickets")
    if data["source"] not in dict(Ticket.SOURCES):
        raise _fail("source", say('Invalid source given - %s', data['source']))
    assignee = data.get("assignee")
    if assignee and not any(perm.ASSIGN in p for p in all_role_perms(staff)):
        raise _fail("assignee", "Action Denied. You are not allowed to assign/reassign tickets.")
    user = find_or_create_user(staff, data.get("user"), data.get("name", ""), data.get("email", ""))
    subject = data["subject"].strip()
    if not subject:
        raise _fail("subject", "Issue Summary is required")
    fmt = "html" if data.get("html") else "text"
    origin = data.get("from_entry")
    if origin and fmt == "html":
        data = data | {"html": from_entry.restore(staff, origin, data["html"])}
    message = richtext.clean(data["html"]) if fmt == "html" else actions.plain_body(data.get("text", ""))
    if richtext.is_blank(message) if fmt == "html" else not data.get("text", "").strip():
        raise _fail("message", "Message cannot be empty")
    subject = plugins.check("ticket.before_create", subject=subject, message=message, requester_name=user.name,
                            requester_email=user.default_email.address if user.default_email else "",
                            source=data["source"], topic=topic.topic).subject.strip()[:50] or subject
    due = data.get("duedate")
    if due and due <= timezone.now():
        raise _fail("duedate", "Due date must be in the future")
    given = {str(k): v for k, v in (data.get("fields") or {}).items()}
    ticket_form = Form.objects.filter(type="T").order_by("pk").first()
    if data.get("priority") and not TicketPriority.objects.filter(pk=data["priority"]).exists():
        raise _fail("priority", "Invalid selection")

    address = user.default_email.address if user.default_email else data.get("email", "")
    seen = {"name": user.name, "email": address, "subject": subject, "body": message.strip()}
    off = disabled_fields(topic)
    for form in ([ticket_form] if ticket_form else []) + topic_forms(topic):
        for fld, text in _form_values(form, given, off.get(form.pk, ())):
            if fld.type != "files":
                seen[f"field.{fld.pk}"] = text
    outcome = filters.evaluate(seen, address, topic_id=topic.pk)
    values = outcome.values
    if "topic" in values and values["topic"] != topic.pk:
        topic = HelpTopic.objects.get(pk=values["topic"])
        off = disabled_fields(topic)

    now = timezone.now()
    if "department" in values:
        dept = Department.objects.get(pk=values["department"])
    dept = dept or (topic.dept if topic.dept_id else None) or Department.objects.get(pk=int(core_config("default_dept_id", 1)))
    status_id = values.get("status") or (topic.status_id or None) or int(core_config("default_ticket_status_id", 1))
    status = TicketStatus.objects.filter(pk=status_id).first() or TicketStatus.objects.get(pk=int(core_config("default_ticket_status_id", 1)))
    priority = None
    if wanted_priority := values.get("priority") or data.get("priority"):
        priority = TicketPriority.objects.filter(pk=wanted_priority).first()
    priority = priority or (topic.priority if topic.priority_id else None) or TicketPriority.objects.get(pk=int(core_config("default_priority_id", 2)))
    # Ticket::create(): a plan from a filter, else the help topic's, wins; then the department's, the topic's, the default
    trump = values.get("sla") or (topic.sla_id or None)
    default_sla = Sla.objects.filter(pk=int(core_config("default_sla_id", 0) or 0)).first()
    chosen_sla = (Sla.objects.filter(pk=trump).first() if trump else None) \
        or (dept.sla if dept.sla_id else None) or (topic.sla if topic.sla_id else None) or default_sla

    uploads = files.by_tokens(data.get("attachments") or [])
    organisation = user.org

    ticket = Ticket.objects.create(
        number=new_number(topic), user=user, user_email=None, status=status, dept=dept, sla=chosen_sla, topic=topic, staff=None,
        team=None, email=None, lock=None, flags=0, sort=0, ip_address=ip[:64], source=data["source"], source_extra=None,
        isoverdue=False, isanswered=False, duedate=due, est_duedate=None, created=now, updated=now, lastupdate=now)
    sla_module.update_est_due_date(ticket)
    thread = Thread.objects.create(object_id=ticket.pk, object_type="T", created=now)

    store_forms(ticket, subject, priority, topic, given, now)

    log_event(ticket, staff, "created")
    add_org_collaborators(ticket, thread, user, staff, now)
    first = ThreadEntry.objects.create(
        thread=thread, pid_id=None, staff=None, user=user, type=ThreadEntry.MESSAGE, flags=ORIGINAL_MESSAGE, poster=user.name,
        source=data["source"], title=subject[:255], body=message, format=fmt, ip_address=ip[:64], created=now, updated=now)
    files.attach(first.pk, uploads, files.shown_in(message, uploads))
    if origin:
        from_entry.ticket_created(staff, origin, ticket, first)
    thread.lastmessage = now
    thread.save()

    log_filter_events(ticket, staff, outcome)
    after_commit(lambda: autoreply.filter_emails(outcome, ticket, user.name, address))

    permissions = ticket_permissions(staff, ticket) | {perm.ASSIGN}
    if status.state == "open":
        if assignee:
            actions.assign(ticket, "staff" if "staff" in assignee else "team", assignee.get("staff") or assignee.get("team"), staff,
                           permissions, comments=data.get("note") or "", ip=ip)
        else:
            _default_assignment(ticket, staff, permissions, values, topic, organisation)
    reply = None
    if (response := data.get("response") or "").strip() and perm.REPLY in ticket_permissions(staff, ticket):
        response_fmt = data.get("response_format") or "text"
        if not (richtext.is_blank(response) if response_fmt == "html" else not response.strip()):
            reply = actions.post_entry(ticket, "response", response, "", None, staff, ticket_permissions(staff, ticket), ip,
                                       fmt=response_fmt, reply_to="all" if data.get("notify") else "none", alert=False)
    if (note := (data.get("note") or "").strip()) and not (assignee and status.state == "open"):
        actions.post_entry(ticket, "note", note, "New Ticket", None, staff, permissions, ip, alert=False)
    if values.get("canned"):
        _canned_reply(ticket, first, staff, values["canned"], ip)
    done = Ticket.objects.get(pk=ticket.pk)
    done.reply_entry = reply
    done.first_message = first
    after_commit(lambda: autoreply.check_open_limit(done, user, send_notice=False))  # an agent's ticket: logged, nobody is mailed
    return done


def _default_assignment(ticket: Ticket, staff: Staff, permissions: set[str], values: dict, topic: HelpTopic | None, org) -> None:
    """vars[staffId]/[teamId]: a filter's choice, else the help topic's, else the organisation's account manager."""
    staff_id, team_id = values.get("staff"), values.get("team")
    if staff_id is None and topic and topic.staff_id:
        staff_id = topic.staff_id
    elif team_id is None and topic and topic.team_id:
        team_id = topic.team_id
    if org and org.status & ORG_ASSIGN_MANAGER and org.manager:
        code, who = org.manager[:1], org.manager[1:]
        if who.isdigit():
            if staff_id is None and code == "s":
                staff_id = int(who)
            elif team_id is None and code == "t":
                team_id = int(who)
    for kind, who in (("staff", staff_id), ("team", team_id)):
        if who:
            try:
                actions.assign(ticket, kind, who, staff, permissions)
            except Problem:
                continue  # somebody who cannot take tickets in this department is skipped, as the PHP does


def _canned_reply(ticket: Ticket, message: ThreadEntry, staff: Staff, canned_id: int, ip: str,
                  mail: dict | None = None) -> bool:
    """Ticket::postCannedReply(): the reply and its files are stored; with `mail` the requester is sent it too, using the
    "ticket.autoreply" template (the dict holds the message-id headers of the mail being answered)."""
    canned = CannedResponse.objects.filter(pk=canned_id, isenabled=1).first()
    if canned is None:
        return False
    owner = ticket.user
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    scope = notices.ticket_scope(ticket, owner, staff, owner.default_email.address if owner and owner.default_email else "",
                                 ticket.dept, cdata)
    scope["recipient"] = {"name": NameValue(owner.name if owner else "")}
    text = render(canned.response, scope)
    now = timezone.now()
    thread = actions.thread_of(ticket)
    entry = ThreadEntry.objects.create(
        thread=thread, pid_id=message.pk, staff=staff if staff.pk else None, user=None, type=ThreadEntry.RESPONSE, flags=0,
        poster="SYSTEM (Canned Reply)", source="", title="", body=richtext.clean(text), format="html", ip_address=ip[:64],
        created=now, updated=now)
    for att in kb_files.Attachment.objects.filter(type=kb_files.CANNED, object_id=canned.pk):
        kb_files.Attachment.objects.create(object_id=entry.pk, type=files.ENTRY, file_id=att.file_id, name=att.name,
                                           inline=att.inline, lang=None)
    thread.lastresponse = now
    thread.save()
    ticket.isanswered = False
    ticket.save()
    if mail is not None:
        actions.after_commit(lambda: autoreply.canned_reply(ticket, message, entry, mail))
    return True
