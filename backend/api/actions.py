import html
import json
import re
from types import SimpleNamespace

from django.db import transaction
from django.utils import timezone

from osticket.models import (
    Attachment,
    Config,
    Department,
    Draft,
    Event,
    FormEntry,
    FormEntryValue,
    Staff,
    StaffDeptAccess,
    Task,
    Team,
    Thread,
    ThreadCollaborator,
    ThreadEntry,
    ThreadEntryEmail,
    ThreadEntryMerge,
    ThreadEvent,
    ThreadReferral,
    Ticket,
    TicketCdata,
    TicketStatus,
    User,
)

from . import banlist, field_files, locks, plugins, richtext, sla, webhooks
from . import permissions as perm
from .files import attach as attach_files
from .files import shown_in
from .hooks import after_commit
from .i18n import N_
from .i18n.current import say
from .problems import Problem
from .visibility import department_ids

DEPT_DISABLE_AUTO_CLAIM = 0x2
REPLY_ALL, REPLY_USER = 0x100, 0x200
DEPT_ASSIGN_MEMBERS_ONLY = 0x1
DEPT_ASSIGN_PRIMARY_ONLY = 0x10
DEPT_DISABLE_REOPEN_AUTO_ASSIGN = 0x20
DEPT_ARCHIVED = 0x8
TASK_OPEN = 0x1
ENTRY_BALANCED = 0x40


def core_config(key: str, default=None):
    value = Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first()
    return default if value is None else value


def core_flag(key: str, default: bool) -> bool:
    return str(core_config(key, "1" if default else "0")) not in ("0", "", "false")


def denied() -> Problem:
    return Problem(403, "forbidden", "Action denied. Contact admin for access")


def require(permissions: set[str], needed: str) -> None:
    if needed not in permissions:
        raise denied()


def thread_of(ticket: Ticket) -> Thread:
    thread = Thread.objects.filter(object_id=ticket.pk, object_type__in=("T", "C")).first()  # "C": a merged ticket
    if thread is None:
        raise Problem(409, "no-thread", "This ticket has no conversation to add to")
    return thread


def log_event(ticket: Ticket, staff: Staff, state: str, data: dict | None = None, annul: str | None = None, *,
              username: str | None = None, user_id: int | None = None) -> None:
    """Thread::getEvents()->log(): one thread_event row, and earlier events of the `annul` kind are struck out."""
    thread = thread_of(ticket)
    event_id = Event.objects.filter(name=state).values_list("pk", flat=True).first()
    if event_id is None:
        return
    if annul and (annul_id := Event.objects.filter(name=annul).values_list("pk", flat=True).first()):
        ThreadEvent.objects.filter(thread=thread, event_id=annul_id).update(annulled=1)
    ThreadEvent.objects.create(
        thread=thread, thread_type="T", event_id=event_id,
        staff_id=ticket.staff_id or staff.pk or None,  # None is stored as 0
        team_id=ticket.team_id or None, dept_id=ticket.dept_id or None, topic_id=ticket.topic_id or None,
        data=json.dumps(data, separators=(",", ":")) if data else None,
        username=username or staff.username, uid=user_id or staff.pk, uid_type="U" if user_id else "S", annulled=0, timestamp=timezone.now())
    if state in ("assigned", "transferred", "edited", "reopened"):
        plugins.emit(f"ticket.{state}", ticket.pk)


def _status_properties(status: TicketStatus) -> dict:
    try:
        data = json.loads(status.properties or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _reopenable(ticket: Ticket) -> bool:
    status = ticket.status
    props = _status_properties(status)
    if status.state == "closed" and not (props.get("allowreopen") and props.get("reopenstatus")):
        return False
    if ticket.dept and ticket.dept.flags & DEPT_ARCHIVED:
        return False
    return not (ticket.topic and ticket.topic.flags & 0x8)  # help topic archived


def _available(staff: Staff) -> bool:
    return bool(staff.isactive and not staff.onvacation)


def _can_access(staff: Staff, dept_id: int) -> bool:
    return dept_id in department_ids(staff)


def _last_respondent(ticket: Ticket) -> Staff | None:
    entry = (ThreadEntry.objects.filter(thread__object_id=ticket.pk, thread__object_type=Thread.TICKET,
                                        type=ThreadEntry.RESPONSE, staff__isnull=False)
             .exclude(staff_id=0).order_by("-pk").select_related("staff").first())
    return entry.staff if entry else None


def clear_overdue(ticket: Ticket) -> None:
    now = timezone.now()
    ticket.isoverdue = False
    if ticket.duedate and ticket.duedate <= now:
        ticket.duedate = None
    if ticket.est_duedate and ticket.est_duedate <= now:
        ticket.est_duedate = None


def _close_blockers(ticket: Ticket) -> str | None:
    from . import fields  # a late import: fields uses this module too
    if missing := fields.missing_required_fields(ticket):
        names = ", ".join(f.label for f in missing)
        return f"This ticket is missing data on one or more required fields ({names}) and cannot be closed"
    if Task.objects.filter(object_id=ticket.pk, object_type="T").extra(where=["flags & %s"], params=[TASK_OPEN]).exists():
        return N_("This ticket has open tasks and cannot be closed")
    if core_flag("require_topic_to_close", False) and not ticket.topic_id:
        return N_("This ticket is missing a Help Topic and cannot be closed")
    return None


@transaction.atomic
def set_status(ticket: Ticket, new: TicketStatus, staff: Staff, permissions: set[str], *, force: bool = False) -> None:
    if new.state not in ("open", "closed"):
        raise Problem(422, "invalid-status", "Unknown status")
    if new.state == "closed":
        require(permissions, perm.CLOSE)
    if ticket.status_id == new.pk:
        return
    now = timezone.now()
    had_status = bool(ticket.status_id)
    was_closed = ticket.status.state == "closed"
    refer_to: Staff | None = None
    event: tuple[str, dict | None, str] | None = None
    if new.state == "closed":
        if not force and (blocker := _close_blockers(ticket)):
            raise Problem(422, "cannot-close", blocker)
        refer_to = ticket.staff or staff
        ticket.closed = ticket.lastupdate = now
        ticket.staff = staff
        clear_overdue(ticket)
        event = ("closed", {"status": [new.pk, new.name]}, "closed")
    else:
        if was_closed and _reopenable(ticket):
            keeper = ticket.staff or _last_respondent(ticket)
            if (not (ticket.dept and ticket.dept.flags & DEPT_DISABLE_REOPEN_AUTO_ASSIGN)
                    and keeper and _available(keeper) and _can_access(keeper, ticket.dept_id)):
                ticket.staff = keeper
            else:
                ticket.staff = None
        if was_closed:
            ticket.closed = None
            ticket.lastupdate = ticket.reopened = now
            event = ("reopened", None, "closed")
            ticket.isanswered = False
    ticket.status = new
    ticket.updated = now
    ticket.save()
    if was_closed and new.state == "open":
        sla.update_est_due_date(ticket)  # the grace period counts from the reopening
    if refer_to and core_flag("auto_refer_closed", True):
        _refer(ticket, refer_to)
    if event:
        log_event(ticket, staff, event[0], event[1], event[2])
        if new.state == "closed":
            Draft.objects.filter(namespace__regex=rf"^ticket\..*\.{ticket.pk}$").delete()
    elif had_status:
        log_event(ticket, staff, "edited", {"status": new.pk})
    if new.state == "closed":
        webhooks.send("ticket.closed", ticket)


def _refer(ticket: Ticket, staff: Staff) -> None:
    thread = thread_of(ticket)
    if not ThreadReferral.objects.filter(thread=thread, object_id=staff.pk, object_type="S").exists():
        ThreadReferral.objects.create(thread=thread, object_id=staff.pk, object_type="S", created=timezone.now())


def _reopen_status(ticket: Ticket) -> TicketStatus | None:
    """Ticket::reopen(): the closed status's own reopen status, else the default ticket status."""
    props = _status_properties(ticket.status)
    wanted = props.get("reopenstatus") if props.get("allowreopen") else None
    wanted = wanted or core_config("default_ticket_status_id")
    return TicketStatus.objects.filter(pk=int(wanted)).first() if wanted else None


def _dept_can_assign(dept: Department | None, who) -> bool:
    if dept is None:
        return False
    if isinstance(who, Staff):
        if dept.flags & DEPT_ASSIGN_PRIMARY_ONLY and who.dept_id != dept.pk:
            return False
        if dept.flags & DEPT_ASSIGN_MEMBERS_ONLY and not (
                who.dept_id == dept.pk or StaffDeptAccess.objects.filter(staff_id=who.pk, dept_id=dept.pk).exists()):
            return False
        return _available(who)
    return isinstance(who, Team) and bool(who.flags & 1)  # teams: enabled flag


def assignable_agents(dept: Department) -> list[Staff]:
    return [s for s in Staff.objects.filter(isactive=True, onvacation=False).order_by("firstname", "lastname")
            if _dept_can_assign(dept, s)]


def assignable_teams(dept: Department) -> list[Team]:
    return [t for t in Team.objects.order_by("name") if _dept_can_assign(dept, t)]


@transaction.atomic
def unassign(ticket: Ticket) -> None:
    if ticket.status.state != "open" or not (ticket.staff_id or ticket.team_id):
        return
    ticket.staff = None
    ticket.team = None
    ticket.updated = timezone.now()
    ticket.save()


def _reopen_after_assignment(ticket: Ticket, staff: Staff, permissions: set[str]) -> None:
    if ticket.status.state != "closed":
        return
    if (target := _reopen_status(ticket)) is None:
        raise Problem(422, "cannot-reopen", "Unable to reopen the ticket")
    set_status(ticket, target, staff, permissions | {perm.CLOSE})


@transaction.atomic
def assign(ticket: Ticket, kind: str, who_id: int, staff: Staff, permissions: set[str], *, comments: str = "",
           ip: str = "", alert: bool = True) -> None:
    require(permissions, perm.ASSIGN)
    who = Staff.objects.filter(pk=who_id).first() if kind == "staff" else Team.objects.filter(pk=who_id).first()
    if who is None or not _dept_can_assign(ticket.dept, who):
        raise Problem(422, "cannot-assign", "Permission denied")
    now = timezone.now()
    if kind == "staff":
        if ticket.team_id:
            ticket.team = None
        ticket.staff = who
        ticket.updated = now
        ticket.save()
        _reopen_after_assignment(ticket, staff, permissions)
        log_event(ticket, staff, "assigned", {"claim": True} if who.pk == staff.pk else {"staff": who.pk})
    else:
        if ticket.staff_id and ticket.status.state != "closed":
            ticket.staff = None
        ticket.team = who
        if ticket.status.state == "closed":
            ticket.staff = None
        ticket.updated = now
        ticket.save()
        _reopen_after_assignment(ticket, staff, permissions)
        log_event(ticket, staff, "assigned", {"team": who.pk})
    thread = thread_of(ticket)
    ThreadReferral.objects.filter(thread=thread, object_id=who.pk, object_type="S" if kind == "staff" else "E").delete()
    note = None
    if comments and not richtext.is_blank(richtext.clean(comments)):
        if kind == "staff" and who.pk == staff.pk:
            title = f"Ticket claimed by {_poster_name(staff)}"
        else:
            title = f"Ticket Assigned to {_poster_name(who) if kind == 'staff' else who.name}"
        note = post_entry(ticket, "note", comments, title, None, staff, permissions, ip, fmt="html", alert=False)
    if alert and not (kind == "staff" and who.pk == staff.pk):
        notify_staff("assignment", ticket, staff, who, note)


@transaction.atomic
def is_manager(staff: Staff, ticket: Ticket) -> bool:
    return bool(ticket.dept_id) and ticket.dept.manager_id == staff.pk


def set_answered(ticket: Ticket, answered: bool, staff: Staff, permissions: set[str]) -> None:
    if not is_manager(staff, ticket):
        require(permissions, perm.MARK_ANSWERED)
    if ticket.isanswered != answered:
        ticket.isanswered = answered
        ticket.updated = timezone.now()
        ticket.save()


def plain_body(text: str) -> str:
    """TextThreadEntryBody::getClean(): blank runs collapsed, the characters < > & " ' written as entities."""
    text = re.sub(r"\n{3,}", "\n\n", (text or "").replace("\r\n", "\n").strip())
    return html.escape(text, quote=True).replace("&#x27;", "&#039;")


def _poster_name(staff: Staff) -> str:
    return " ".join(filter(None, [staff.firstname, staff.lastname])) or staff.username


def post_entry(ticket: Ticket, kind: str, text: str, title: str, status: TicketStatus | None, staff: Staff,
               permissions: set[str], ip: str, *, alert: bool = True, **options) -> ThreadEntry:
    if kind == "response":
        _ask_plugins(ticket, text, staff)
    with webhooks.held():
        entry = _post_entry(ticket, kind, text, title, status, staff, permissions, ip, **options)
        if kind == "response":
            webhooks.send("staff.reply", ticket, entry)
        elif entry.staff_id:
            webhooks.send("staff.note", ticket, entry)
    if alert:
        notify_staff("activity", ticket, staff, entry, N_("New Response") if kind == "response" else N_("New Internal Note"))
    return entry


def _ask_plugins(ticket: Ticket, text: str, staff: Staff) -> None:
    user = ticket.user
    plugins.check("reply.before_post", subject=TicketCdata.objects.filter(ticket=ticket).values_list("subject", flat=True).first() or "",
                  message=text, requester_name=user.name if user else "",
                  requester_email=user.default_email.address if user and user.default_email else "",
                  source=ticket.source or "", topic=ticket.topic.topic if ticket.topic_id else "")


def notify_staff(name: str, *args) -> None:
    def job():
        from .mail import alerts
        getattr(alerts, name)(*args)

    after_commit(job)


@transaction.atomic
def _post_entry(ticket: Ticket, kind: str, text: str, title: str, status: TicketStatus | None, staff: Staff,
               permissions: set[str], ip: str, *, fmt: str = "text", files: list | None = None,
               reply_to: str = "none") -> ThreadEntry:
    if locks.enabled() and locks.acquire(ticket, staff) is None:
        raise Problem(409, "locked", "Action Denied. Ticket is locked by someone else!")
    thread = thread_of(ticket)
    now = timezone.now()
    if fmt == "html":
        text_clean = richtext.clean(text)
        body = text_clean
        if richtext.is_blank(text_clean):
            text = ""
    else:
        body = plain_body(text)
    title = html.escape((title or "").strip(), quote=True)[:255]
    if kind == "response":
        require(permissions, perm.REPLY)
        owner_email = ticket.user.default_email.address if ticket.user and ticket.user.default_email else ""
        if banlist.is_banned(owner_email):
            raise Problem(422, "banned", "Email is in banlist. Must be removed to reply.",
                          errors={"body": ["Email is in banlist. Must be removed to reply."]})
        minimum = max(0, int(core_config("min_staff_reply_chars", 10) or 0))
        if not text.strip():
            raise Problem(422, "invalid", "Response required", errors={"body": ["Response required"]})
        if minimum and len(text.strip()) < minimum:
            msg = say("Response must be at least %s characters", minimum)
            raise Problem(422, "invalid", msg, errors={"body": [msg]})
        pid = (ThreadEntry.objects.filter(thread=thread, type=ThreadEntry.MESSAGE).order_by("-pk")
               .values_list("pk", flat=True).first())
    else:
        if not text.strip() and not title:
            raise Problem(422, "invalid", "Note title or content is required",
                          errors={"body": ["Note title or content is required"]})
        pid = None
    flags, recipients = 0, None
    if kind == "response":
        from .mail import notices  # a late import: the mail code needs the models only
        listed = notices.recipient_map(ticket, thread, reply_to)
        if listed:
            recipients = json.dumps(listed, separators=(",", ":"), ensure_ascii=False)
            flags = REPLY_ALL if sum(len(v) for v in listed.values()) > 1 else REPLY_USER
    entry = ThreadEntry.objects.create(
        thread=thread, pid_id=pid, staff=staff, user=None, type=ThreadEntry.RESPONSE if kind == "response" else ThreadEntry.NOTE,
        recipients=recipients, flags=flags, poster=_poster_name(staff), source="", title=title, body=body or "-", format=fmt,
        ip_address=ip, created=now, updated=now)
    if files:
        attach_files(entry.pk, files, shown_in(body, files))
    if kind == "response":
        thread.lastresponse = now
        thread.save()
        if status is not None and status.pk != ticket.status_id:
            set_status(ticket, status, staff, permissions)
        if (core_flag("auto_claim_tickets", True) and not (ticket.dept and ticket.dept.flags & DEPT_DISABLE_AUTO_CLAIM)
                and ticket.status.state == "open" and not ticket.staff_id):
            ticket.staff = staff
        ticket.isanswered = True
        ticket.updated = now
        ticket.save()
        Draft.objects.filter(namespace=f"ticket.response.{ticket.pk}", staff_id=staff.pk).delete()
    else:
        if status is not None and status.pk != ticket.status_id:
            set_status(ticket, status, staff, permissions)
        ticket.updated = now
        ticket.save()
        Draft.objects.filter(namespace=f"ticket.note.{ticket.pk}", staff_id=staff.pk).delete()
    locks.release(ticket, staff)
    return entry


SLA_TRANSIENT = 0x8
FLAG_COMBINE, FLAG_SEPARATE, FLAG_LINKED, FLAG_PARENT = 0x1, 0x2, 0x8, 0x10


@transaction.atomic
def transfer(ticket: Ticket, dept: Department, comments: str, refer: bool, staff: Staff, permissions: set[str], ip: str) -> None:
    require(permissions, perm.TRANSFER)
    if dept.pk == ticket.dept_id:
        raise Problem(422, "invalid", "Ticket already in the department", errors={"department": ["Ticket already in the department"]})
    old = ticket.dept
    ticket.dept = dept
    if ticket.status.state == "open" and ticket.staff and dept.flags & DEPT_ASSIGN_MEMBERS_ONLY and not (
            ticket.staff.dept_id == dept.pk or StaffDeptAccess.objects.filter(staff_id=ticket.staff_id, dept_id=dept.pk).exists()):
        ticket.staff = None
    ticket.updated = timezone.now()
    ticket.save()
    _reopen_after_assignment(ticket, staff, permissions)
    if dept.sla_id and (not ticket.sla_id or (ticket.sla and ticket.sla.flags & SLA_TRANSIENT)):
        ticket.sla_id = dept.sla_id
        ticket.save()
        sla.update_est_due_date(ticket)
    log_event(ticket, staff, "transferred", {"dept": dept.name})
    ThreadReferral.objects.filter(thread=thread_of(ticket), object_id=dept.pk, object_type="D").delete()
    note = None
    if comments.strip():
        title = f"Ticket transferred from {old.name if old else ''} to {dept.name}"
        note = post_entry(ticket, "note", comments, title, None, staff, permissions, ip, alert=False)
    notify_staff("transfer", ticket, staff, note)
    if refer and old:
        thread = thread_of(ticket)
        if not ThreadReferral.objects.filter(thread=thread, object_id=old.pk, object_type="D").exists():
            ThreadReferral.objects.create(thread=thread, object_id=old.pk, object_type="D", created=timezone.now())


@transaction.atomic
def delete_ticket(ticket: Ticket, staff: Staff, permissions: set[str]) -> None:
    require(permissions, perm.DELETE)
    thread = thread_of(ticket)
    snapshot = SimpleNamespace(pk=ticket.pk, staff_id=ticket.staff_id, team_id=ticket.team_id, dept_id=ticket.dept_id,
                               topic_id=ticket.topic_id)
    # tickets merged into this one become ordinary tickets again
    for child in Ticket.objects.filter(ticket_pid=ticket.pk):
        child.ticket_pid = None
        child.flags &= ~(FLAG_COMBINE | FLAG_SEPARATE | FLAG_LINKED | FLAG_PARENT)
        child.save()
        Thread.objects.filter(object_id=child.pk, object_type__in=("C", "T")).update(object_type="T")
    if ticket.ticket_pid_id:
        parent = Ticket.objects.filter(pk=ticket.ticket_pid_id).first()
        if parent and parent.flags & FLAG_PARENT and not Ticket.objects.filter(ticket_pid=parent.pk).exclude(pk=ticket.pk).exists():
            parent.flags &= ~(FLAG_COMBINE | FLAG_SEPARATE | FLAG_LINKED | FLAG_PARENT)
            parent.save()
    entries = ThreadEntry.objects.filter(thread=thread)
    entry_ids = list(entries.values_list("pk", flat=True))
    if not ticket.ticket_pid_id:  # a merged child's conversation belongs to the parent
        Attachment.objects.filter(type="H", object_id__in=entry_ids).delete()
        ThreadEntryEmail.objects.filter(thread_entry_id__in=entry_ids).delete()
        ThreadEntryMerge.objects.filter(thread_entry_id__in=entry_ids).delete()
        ThreadCollaborator.objects.filter(thread=thread).delete()
        ThreadReferral.objects.filter(thread=thread).delete()
        entries.delete()
        ThreadEvent.objects.filter(thread=thread).update(thread=None)
        Thread.objects.filter(pk=thread.pk).delete()
    field_files.delete(FormEntry.objects.filter(object_type="T", object_id=ticket.pk))
    cdata_ids = list(FormEntry.objects.filter(object_type="T", object_id=ticket.pk).values_list("pk", flat=True))
    FormEntryValue.objects.filter(entry_id__in=cdata_ids).delete()
    FormEntry.objects.filter(pk__in=cdata_ids).delete()
    Draft.objects.filter(namespace__regex=rf"^ticket\..*\.{ticket.pk}$").delete()
    TicketCdata.objects.filter(ticket_id=ticket.pk).delete()
    Ticket.objects.filter(pk=ticket.pk).delete()
    event_id = Event.objects.filter(name="deleted").values_list("pk", flat=True).first()
    if event_id:
        ThreadEvent.objects.create(
            thread_id=thread.pk, thread_type="T", event_id=event_id, staff_id=snapshot.staff_id or staff.pk,
            team_id=snapshot.team_id or None, dept_id=snapshot.dept_id or None, topic_id=snapshot.topic_id or None,
            data=None, username=staff.username, uid=staff.pk, uid_type="S", annulled=0, timestamp=timezone.now())


COLLAB_ACTIVE, COLLAB_CC = 0x1, 0x2


@transaction.atomic
def change_owner(ticket: Ticket, user: User, staff: Staff, permissions: set[str]) -> None:
    require(permissions, perm.EDIT)
    if ticket.user_id == user.pk:
        raise Problem(422, "invalid", "That user is already the owner of the ticket")
    ticket.user = user
    ticket.updated = timezone.now()
    ticket.save()
    ThreadCollaborator.objects.filter(thread=thread_of(ticket), user_id=user.pk).delete()
    log_event(ticket, staff, "edited", {"owner": user.pk, "fields": {"Ticket Owner": user.name}})


@transaction.atomic
def add_collaborator(ticket: Ticket, user: User, staff: Staff, permissions: set[str]) -> ThreadCollaborator:
    require(permissions, perm.EDIT)
    thread = thread_of(ticket)
    if user.pk == ticket.user_id:
        raise Problem(422, "invalid", "Ticket Owner cannot be a Collaborator")
    if ThreadCollaborator.objects.filter(thread=thread, user_id=user.pk).exists():
        raise Problem(409, "already-collaborator", say('%s is already a collaborator', user.name))
    now = timezone.now()
    collab = ThreadCollaborator.objects.create(thread=thread, user=user, flags=COLLAB_ACTIVE | COLLAB_CC, role="M",
                                               created=now, updated=now)
    log_event(ticket, staff, "collab", {"add": {str(user.pk): {"name": user.name}}})
    return collab


@transaction.atomic
def remove_collaborator(ticket: Ticket, user_id: int, staff: Staff, permissions: set[str]) -> None:
    require(permissions, perm.EDIT)
    rows = ThreadCollaborator.objects.filter(thread=thread_of(ticket), user_id=user_id).select_related("user")
    collab = rows.first()
    if collab is None:
        raise Problem(404, "not-found", "No such collaborator")
    name = collab.user.name if collab.user else ""
    rows.delete()
    log_event(ticket, staff, "collab", {"del": [name]})


@transaction.atomic
def mark_overdue(ticket: Ticket, staff: Staff) -> None:
    """Only the department's manager may flag a ticket overdue (Dept::isManager)."""
    if not ticket.dept or ticket.dept.manager_id != staff.pk:
        raise Problem(403, "forbidden", "Permission Denied. You are not allowed to flag tickets overdue")
    if ticket.status.state != "open":
        raise Problem(422, "invalid", "Only open tickets can be marked overdue")
    if ticket.isoverdue:
        return
    ticket.isoverdue = True
    ticket.updated = timezone.now()
    ticket.save()
    log_event(ticket, staff, "overdue")
    notify_staff("overdue", ticket, staff)
