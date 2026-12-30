"""Incoming e-mail: TicketApiController::processEmail(), Thread::postEmail() and Ticket::create() for the "Email" origin."""

import html
import json
import logging
import re
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from osticket.models import (
    Department,
    Email,
    HelpTopic,
    Sla,
    Staff,
    Task,
    Thread,
    ThreadCollaborator,
    ThreadEntry,
    ThreadEntryEmail,
    ThreadEntryMerge,
    Ticket,
    TicketPriority,
    TicketStatus,
    User,
    UserEmail,
)

from .. import actions, banlist, create, files, filters, merge, plugins, richtext, syslog, tasks, webhooks
from .. import permissions as perm
from .. import sla as sla_module
from ..i18n.current import say
from ..problems import Problem
from . import autoreply, notices
from .alerts import can_see
from .messageid import decode
from .notices import system_actor
from .parse import Incoming, parse, urgency_of

log = logging.getLogger("api.intake")
ORIGINAL_MESSAGE, COLLABORATOR = 0x1, 0x20
MESSAGE_ID = re.compile(r"<([^>@]+@[^>]+)>")
TICKET_NUMBER = re.compile(r"#(\w[\w\-./]*\w|\w)")


class Denied(Exception):
    """The mail is refused on purpose; it still counts as processed so it leaves the mailbox. `log` is a (title, text)
    for the system log, written after the failed transaction is rolled back."""

    def __init__(self, message: str, log: tuple[str, str] | None = None):
        super().__init__(message)
        self.log = log


@dataclass
class Result:
    kind: str
    ticket: Ticket | None = None
    entry: ThreadEntry | None = None


def process(raw: bytes, email_id: int | None) -> Result:
    inc = parse(raw)
    try:
        with transaction.atomic(), webhooks.held():
            return _process(inc, email_id)
    except Denied as denied:
        _remember(None, inc, email_id)
        if denied.log:
            syslog.warning(*denied.log, alert=False)
        raise


def strip_quoted_reply(inc: Incoming) -> None:
    """ThreadEntryBody::stripQuotedReply(): with the setting on, everything from the reply separator on is the quoted
    conversation and is dropped (only when something precedes it). Pictures that were only in the dropped part go too."""
    if notices.config("strip_quoted_reply", "0") in ("0", ""):
        return
    tag = notices.config("reply_separator")
    if not tag or not inc.body:
        return
    for needle in dict.fromkeys((tag, html.escape(tag, quote=False), html.escape(tag))) if inc.html else (tag,):
        if needle and needle in inc.body:
            kept = inc.body.split(needle, 1)[0]
            if re.sub(r"<[^>]*>|&nbsp;|\s", "", kept) if inc.html else kept.strip():
                before = {m.group(3) for m in CID_IMAGE.finditer(inc.body)}
                inc.body = richtext.clean(kept) if inc.html else kept
                after = {m.group(3) for m in CID_IMAGE.finditer(inc.body)}
                gone = {c.strip().lower() for c in before - after}
                inc.attachments = [a for a in inc.attachments if not (a.cid and a.cid.lower() in gone)]
            return


def _process(inc: Incoming, email_id: int | None) -> Result:
    strip_quoted_reply(inc)
    if inc.mid and ThreadEntryEmail.objects.filter(mid=inc.mid).exists():
        return Result("duplicate")
    if inc.email and banlist.is_banned(inc.email):
        raise Denied(f"Email from banned address denied: {inc.email}")
    if found := locate(inc):
        target, entry, sender, passive = found
        if isinstance(target, Task):
            return _task_note(target, entry, sender["staff"], inc, email_id)
        if result := post(target, entry, sender, passive, inc, email_id):
            return result
    return _open(inc, email_id)


def _remember(entry: ThreadEntry | None, inc: Incoming, email_id: int | None) -> None:
    if not inc.mid:
        return
    own = Email.objects.filter(email__in=inc.delivered_to).values_list("pk", flat=True).first() or email_id
    ThreadEntryEmail.objects.create(thread_entry=entry, email_id=own or None, mid=inc.mid,
                                    headers=inc.headers or None)


def _candidates(inc: Incoming) -> list[str]:
    found: list[str] = []
    for header in (inc.mid, inc.in_reply_to, inc.references):
        found += list(reversed(MESSAGE_ID.findall(header or "")))
    if inc.marker and inc.marker not in found:
        found.append(inc.marker)
    return found


def sender_of(ticket: Ticket, thread: Thread, address: str) -> dict | None:
    """Thread::getEmailSender(): the ticket owner, a collaborator or an agent who may see the ticket."""
    if not address:
        return None
    mail = UserEmail.objects.filter(address__iexact=address).select_related("user").first()
    if mail:
        if mail.user_id == ticket.user_id:
            return {"kind": "owner", "user": mail.user}
        if ThreadCollaborator.objects.filter(thread=thread, user_id=mail.user_id).exists():
            return {"kind": "collab", "user": mail.user}
    staff = Staff.objects.filter(email__iexact=address, isactive=True).first()
    if staff and can_see(staff, ticket):
        return {"kind": "staff", "staff": staff}
    return None


def locate(inc: Incoming):
    """ThreadEntry::lookupByEmailHeaders(): by our own signed message-id, by any message-id seen before, then by [#number]."""
    candidates = _candidates(inc)
    for mid in candidates:
        info = decode(mid)
        entry = ThreadEntry.objects.filter(pk=info["entry_id"], thread_id=info["thread_id"]).first() if info and info["entry_id"] else None
        if entry and (found := _reply_target(entry, inc.email)):
            return found[0], entry, found[1], False
    if candidates:
        known = ThreadEntryEmail.objects.filter(mid__in=[f"<{m}>" for m in candidates]).exclude(thread_entry_id=0).first()
        entry = ThreadEntry.objects.filter(pk=known.thread_entry_id).select_related("thread").first() if known else None
        if entry and (found := _reply_target(entry, inc.email)):
            return found[0], entry, found[1], True
    number = TICKET_NUMBER.search(inc.subject or "")
    ticket = Ticket.objects.filter(number=number.group(1)).first() if number and inc.email else None
    if ticket:
        thread = actions.thread_of(ticket)
        sender = sender_of(ticket, thread, inc.email)
        if sender and sender["kind"] != "staff":
            last = ThreadEntry.objects.filter(thread=thread, type=ThreadEntry.MESSAGE).order_by("-pk").first()
            return ticket, last, sender, False
    return None


def _reply_target(entry: ThreadEntry, address: str):
    """(ticket or task, sender) when this address may continue the entry's conversation."""
    thread = entry.thread
    if thread.object_type == tasks.OBJECT:
        # a task has no requester: only an agent who may see it can add to it by mail
        task = Task.objects.filter(pk=thread.object_id).first()
        staff = Staff.objects.filter(email__iexact=address, isactive=True).first() if address else None
        if task and staff and Task.objects.filter(tasks.visible_tasks(staff), pk=task.pk).exists():
            return task, {"kind": "staff", "staff": staff}
        return None
    if (ticket := _ticket_of(thread)) and (sender := sender_of(ticket, thread, address)):
        return ticket, sender
    return None


def _task_note(task: Task, parent: ThreadEntry, staff: Staff, inc: Incoming, email_id: int | None) -> Result:
    entry = tasks.add_entry(task, ThreadEntry.NOTE, inc.body or "-", inc.subject or "", staff,
                            fmt="html" if inc.html else "text")
    entry.pid, entry.source = parent, "Email"
    entry.save()
    _store_files(entry, inc)
    _remember(entry, inc, email_id)
    task.updated = timezone.now()
    task.save()
    assignee = task.staff if task.staff_id else None
    tasks.send_alert("activity", task, staff, entry, "New Internal Note", assignee)
    return Result("note", None, entry)


def _ticket_of(thread: Thread) -> Ticket | None:
    return Ticket.objects.filter(pk=thread.object_id).first() if thread.object_type in ("T", "C") else None


def _is_system_address(address: str) -> bool:
    return bool(address) and Email.objects.filter(email__iexact=address).exists()


CID_IMAGE = re.compile(r"""(<img\b[^>]*?\ssrc\s*=\s*)(["'])cid:([^"']+)\2""", re.I | re.S)


def _store_files(entry: ThreadEntry, inc: Incoming) -> None:
    """Keep the mail's attachments. A picture the HTML body shows by Content-ID is stored as an *inline* attachment (not a
    file in the list) and the body points at the stored file's key, as the PHP does (Thread::addEntry)."""
    shown = {m.group(3).strip().lower() for m in CID_IMAGE.finditer(entry.body or "")} if entry.format == "html" else set()
    stored, inline, keys, refused = [], set(), {}, []
    for item in inc.attachments:
        try:
            file = files.store(item.name, item.data, item.mime)
        except Problem as exc:
            log.warning("Attachment %s of %s skipped: %s", item.name, inc.mid, exc.detail)
            refused.append(item.name)
            continue
        stored.append(file)
        if item.cid and item.cid.lower() in shown and file.type in files.INLINE_IMAGES:
            inline.add(file.pk)
            keys[item.cid.lower()] = file.key
    files.attach(entry.pk, stored, inline)
    if keys:
        entry.body = CID_IMAGE.sub(
            lambda m: f"{m.group(1)}{m.group(2)}cid:{keys.get(m.group(3).strip().lower(), m.group(3))}{m.group(2)}", entry.body)
    if refused:  # whoever reads the ticket should know that something was sent and is not here
        line = say('Attachments that were not accepted: %s', ", ".join(refused))
        entry.body += f"<p><em>{html.escape(line)}</em></p>" if entry.format == "html" else f"\n\n{line}"
    if keys or refused:
        entry.save()


def post(ticket: Ticket, parent: ThreadEntry | None, sender: dict, passive: bool, inc: Incoming,
              email_id: int | None, source: str = "Email", ip: str = "") -> Result | None:
    """Thread::postEmail(): a message from the owner or a collaborator, a note from an agent."""
    folded_from = None  # Ticket::postMessage(): a message for a merged child (combine or separate) goes to its parent
    if sender["kind"] != "staff" and ticket.ticket_pid_id and ticket.flags & (actions.FLAG_COMBINE | actions.FLAG_SEPARATE):
        if target := Ticket.objects.filter(pk=ticket.ticket_pid_id).select_related("status").first():
            folded_from, ticket = actions.thread_of(ticket), target
    if ticket.status.state == "closed" and sender["kind"] != "staff" and not actions._reopenable(ticket):
        return None
    system = system_actor()
    thread = actions.thread_of(ticket)
    now = timezone.now()
    fmt = "html" if inc.html else "text"
    if sender["kind"] == "staff":
        staff = sender["staff"]
        entry = ThreadEntry.objects.create(
            thread=thread, pid_id=parent.pk if parent else None, staff=staff, user=None, type=ThreadEntry.NOTE, flags=0,
            poster=actions._poster_name(staff), source="Email", title=(inc.subject or "")[:255], body=inc.body or "-", format=fmt,
            ip_address="", created=now, updated=now)
        _store_files(entry, inc)
        _remember(entry, inc, email_id)
        ticket.updated = now
        ticket.save()
        webhooks.send("staff.note", ticket, entry)
        actions.notify_staff("activity", ticket, staff, entry, "New Internal Note")
        return Result("note", ticket, entry)
    user = sender["user"]
    entry = ThreadEntry.objects.create(
        thread=thread, pid_id=parent.pk if parent else None, staff=None, user=user, type=ThreadEntry.MESSAGE,
        flags=COLLABORATOR if sender["kind"] == "collab" else 0, poster=(inc.name or user.name or inc.email)[:128], source=source,
        title=(inc.subject or "")[:255], body=inc.body or "-", format=fmt, ip_address=ip, created=now, updated=now)
    if folded_from is not None:
        # the entry stays in the parent's conversation, marked as coming from the child's (ThreadEntry::setExtra)
        ThreadEntryMerge.objects.create(thread_entry=entry, data=json.dumps({"thread": folded_from.pk}))
        entry.flags |= merge.ENTRY_CHILD
        entry.save()
        if user.pk != ticket.user_id:
            merge._collaborate(ticket, thread, user.pk, now)
    _store_files(entry, inc)
    _remember(entry, inc, email_id)
    _add_copied(ticket, thread, user, inc, email_id, now)
    thread.lastmessage = now
    thread.save()
    ticket.isanswered = False
    ticket.lastupdate = ticket.updated = now
    ticket.save()
    if ticket.status.state == "closed" and (target := actions._reopen_status(ticket)):
        actions.set_status(ticket, target, system, {perm.CLOSE})
    ticket = Ticket.objects.get(pk=ticket.pk)
    webhooks.send("client.reply", ticket, entry)
    if not (passive or inc.bounce or inc.auto_reply or _is_system_address(inc.email)):
        actions.after_commit(lambda: autoreply.new_message(ticket, entry, user, _headers(inc)))
        actions.notify_staff("new_message", ticket, system, entry)
        # does nothing for e-mail: the sender's own program already copied the collaborators
        actions.after_commit(lambda: notices.collaborator_message_notice(ticket, entry, source))
    return Result("message", ticket, entry)


def _headers(inc: Incoming) -> dict:
    return {"mid": inc.mid, "references": inc.references}


def _add_copied(ticket: Ticket, thread: Thread, sender: User, inc: Incoming, email_id: int | None, now) -> None:
    """Ticket::postMessage(): the other people in To and Cc join as collaborators ("add_email_collabs")."""
    if actions.core_config("add_email_collabs", "1") in ("0", ""):
        return
    ours = {e.lower() for e in Email.objects.values_list("email", flat=True)}
    if not (email_id or any(address in ours for _, address in inc.recipients)):
        return
    delivered = set(inc.delivered_to)
    added = {}
    for name, address in inc.recipients:
        if address in ours or address in delivered or "@" not in address or banlist.is_banned(address):
            continue
        try:
            user = _user_for(inc, address, name)
        except Problem as exc:
            log.warning("%s of %s not added as a collaborator: %s", address, inc.mid, exc.detail)
            continue
        if user.pk == ticket.user_id or ThreadCollaborator.objects.filter(thread=thread, user=user).exists():
            continue
        agent = actions.core_flag("disable_agent_collabs", False) and Staff.objects.filter(email__iexact=address).exists()
        ThreadCollaborator.objects.create(thread=thread, user=user, flags=2 if agent else 3, role="M", created=now, updated=now)
        added[str(user.pk)] = {"name": user.name, "src": "Email"}
    if added:
        actions.log_event(ticket, system_actor(), "collab", {"add": added}, username=sender.name, user_id=sender.pk)


def _user_for(inc: Incoming, address: str, name: str) -> User:
    if existing := UserEmail.objects.filter(address__iexact=address).select_related("user").first():
        return existing.user
    return create.find_or_create_user(system_actor(), None, name or address.split("@", 1)[0], address)


def _open(inc: Incoming, email_id: int | None) -> Result:
    """Ticket::create() for an e-mail: filters, defaults of the receiving address, then the ticket and its first message."""
    if not inc.email or "@" not in inc.email:
        raise Problem(422, "invalid", "The message has no sender address")
    system = system_actor()
    address, name = inc.email, inc.name
    subject = (inc.subject or "").strip() or "[No Subject]"
    what = {"name": name, "email": address, "subject": subject, "body": (inc.body or "").strip(), "reply-to": inc.reply_to,
            "reply-to-name": inc.reply_to_name, "addressee": inc.addressee}
    try:
        to = Email.objects.filter(pk=email_id).first() if email_id else None
        outcome = filters.evaluate(what, address, target="Email", email_id=email_id, topic_id=to.topic_id if to else None)
    except Problem as exc:
        if exc.status_code == 403:
            raise Denied(f"Ticket rejected ({address}) by a filter") from exc
        raise
    values = outcome.values
    address, name = values.get("email", address), values.get("name", name)
    existing = UserEmail.objects.filter(address__iexact=address).select_related("user").first()
    limit = int(actions.core_config("max_open_tickets", 0) or 0)
    if limit and existing and Ticket.objects.filter(user=existing.user, status__state="open").count() >= limit:
        raise Denied(f"Max open tickets ({limit}) reached for {address}",
                     log=(f"Ticket denied - {address}", f"Max open tickets ({limit}) reached for {address}"))
    if existing is None and not actions.core_flag("accept_unregistered_email", True) and not create.org_for_domain(address.split("@", 1)[1]):
        raise Denied(f"Ticket rejected ({address}) (unregistered client)")
    user = _user_for(inc, address, name)

    receiving = Email.objects.filter(pk=email_id).first() if email_id else None
    topic = HelpTopic.objects.filter(pk=values["topic"]).first() if values.get("topic") else None
    if topic is None and receiving and receiving.topic_id and (candidate := receiving.topic) and (candidate.flags or 0) & create.TOPIC_ACTIVE:
        topic = candidate
    topic = topic or HelpTopic.objects.filter(pk=int(actions.core_config("default_help_topic", 0) or 0)).first()
    default_dept = Department.objects.get(pk=int(actions.core_config("default_dept_id", 1)))
    dept = Department.objects.filter(pk=values["department"]).first() if values.get("department") else None
    if dept is None and receiving and receiving.dept_id:
        dept = receiving.dept
        if not dept.flags & filters.DEPT_ACTIVE:
            dept = default_dept
    dept = dept or (topic.dept if topic and topic.dept_id else None) or default_dept
    default_status = int(actions.core_config("default_ticket_status_id", 1))
    status = TicketStatus.objects.filter(pk=values.get("status") or (topic.status_id if topic else None) or default_status).first() \
        or TicketStatus.objects.get(pk=default_status)
    urgency = urgency_of(inc.headers) if actions.core_flag("use_email_priority", False) else 0
    priority = (TicketPriority.objects.filter(pk=values["priority"]).first() if values.get("priority") else None) \
        or (TicketPriority.objects.filter(priority_urgency=urgency).first() if urgency else None) \
        or (receiving.priority if receiving and receiving.priority_id else None) \
        or (topic.priority if topic and topic.priority_id else None) \
        or TicketPriority.objects.get(pk=int(actions.core_config("default_priority_id", 2)))
    trump = values.get("sla") or (topic.sla_id if topic else None)
    default_sla = Sla.objects.filter(pk=int(actions.core_config("default_sla_id", 0) or 0)).first()
    chosen_sla = (Sla.objects.filter(pk=trump).first() if trump else None) \
        or (dept.sla if dept.sla_id else None) or (topic.sla if topic and topic.sla_id else None) or default_sla

    try:
        draft = plugins.check("ticket.before_create", subject=subject, message=inc.body or "", requester_name=name,
                              requester_email=address, source="Email", topic=topic.topic if topic else "")
    except Problem as exc:
        raise Denied(f"Refused by a plugin: {exc.detail}") from None
    subject = draft.subject.strip()[:255] or subject
    now = timezone.now()
    fmt = "html" if inc.html else "text"
    ticket = Ticket.objects.create(
        number=create.new_number(topic), user=user, user_email=None, status=status, dept=dept, sla=chosen_sla, topic=topic, staff=None,
        team=None, email=receiving, lock=None, flags=0, sort=0, ip_address="", source="Email", source_extra=None, isoverdue=False,
        isanswered=False, duedate=None, est_duedate=None, created=now, updated=now, lastupdate=now)
    sla_module.update_est_due_date(ticket)
    thread = Thread.objects.create(object_id=ticket.pk, object_type="T", created=now)
    create.store_forms(ticket, subject, priority, topic, {}, now)
    actions.log_event(ticket, system, "created")
    create.add_org_collaborators(ticket, thread, user, system, now)
    first = ThreadEntry.objects.create(
        thread=thread, pid_id=None, staff=None, user=user, type=ThreadEntry.MESSAGE, flags=ORIGINAL_MESSAGE, poster=(name or user.name)[:128],
        source="Email", title=subject[:255], body=inc.body or "-", format=fmt, ip_address="", created=now, updated=now)
    _store_files(first, inc)
    _remember(first, inc, email_id)
    _add_copied(ticket, thread, user, inc, email_id, now)
    thread.lastmessage = now
    thread.save()
    create.log_filter_events(ticket, system, outcome)
    if status.state == "open":
        create._default_assignment(ticket, system, {perm.ASSIGN}, values, topic, user.org)
    autorespond = values.get("autorespond", True) and not (inc.bounce or inc.auto_reply or _is_system_address(address))
    autorespond = autorespond and not (receiving and receiving.noautoresp) and not (topic and topic.noautoresp)
    if values.get("canned") and create._canned_reply(ticket, first, system, values["canned"], "",
                                                    mail=_headers(inc) if autorespond else None):
        autorespond = False
    ticket = Ticket.objects.get(pk=ticket.pk)
    webhooks.send("ticket.created", ticket, first)
    if autorespond:
        actions.after_commit(lambda: autoreply.new_ticket(ticket, first, _headers(inc)))
    if not inc.bounce:
        actions.notify_staff("new_ticket", ticket, system, first)
    actions.after_commit(lambda: autoreply.filter_emails(outcome, ticket, name or user.name, address))
    actions.after_commit(lambda: autoreply.check_open_limit(ticket, user, send_notice=autorespond))
    return Result("ticket", ticket, first)
