"""A new ticket or task started from a message of another one (TEA_CreateTicket, TEA_CreateTask)."""

import html

from django.utils import timezone

from osticket.models import Attachment, Task, ThreadEntry, Ticket, UserEmail

from . import actions, entries, files, tasks
from .mail.text import html_to_text
from .problems import Problem
from .visibility import visible_tickets


def find(staff, entry_id: int) -> tuple[ThreadEntry, Ticket | None, Task | None]:
    """The entry with the ticket or task it belongs to; 404 when the agent may not see that."""
    entry = ThreadEntry.objects.select_related("thread", "user").filter(pk=entry_id).first()
    ticket = task = None
    if entry and entry.type in (ThreadEntry.MESSAGE, ThreadEntry.RESPONSE, ThreadEntry.NOTE) and not entry.flags & entries.HIDDEN:
        if entry.thread.object_type in ("T", "C"):
            ticket = Ticket.objects.filter(visible_tickets(staff), pk=entry.thread.object_id).first()
        elif entry.thread.object_type == tasks.OBJECT:
            task = Task.objects.filter(tasks.visible_tasks(staff), pk=entry.thread.object_id).first()
    if ticket is None and task is None:
        raise Problem(404, "not-found", "No such message")
    return entry, ticket, task


def _attached(entry: ThreadEntry):
    return Attachment.objects.filter(type=files.ENTRY, object_id=entry.pk).select_related("file")


def _urls(entry: ThreadEntry, ticket: Ticket | None, task: Task | None) -> dict[str, str]:
    base = f"/api/v1/tickets/{ticket.pk}" if ticket else f"/api/v1/tasks/{task.pk}"
    return {f"{base}/attachments/{a.pk}": f"cid:{a.file.key}" for a in _attached(entry) if a.inline}


def seed(staff, entry_id: int) -> dict:
    entry, ticket, task = find(staff, entry_id)
    body = entry.body or ""
    if entry.format == "html":
        for url, cid in _urls(entry, ticket, task).items():
            body = body.replace(cid, url)
    user = entry.user if entry.user_id else None
    address = UserEmail.objects.filter(pk=user.default_email_id).first() if user else None
    return {
        "entry": entry.pk, "ticket": ticket.pk if ticket else None, "format": entry.format, "body": body,
        "text": html_to_text(body) if entry.format == "html" else body,
        "user": {"id": user.pk, "name": user.name, "email": address.address if address else ""} if user else None,
        "files": [{"id": a.pk, "name": a.name or a.file.name, "size": a.file.size} for a in _attached(entry) if not a.inline],
    }


def restore(staff, entry_id: int, body: str) -> str:
    """The pictures the editor showed by their download address are stored as cid: references again."""
    entry, ticket, task = find(staff, entry_id)
    for url, cid in _urls(entry, ticket, task).items():
        body = body.replace(url, cid)
    return body


def copy_files(source: ThreadEntry, target: ThreadEntry) -> None:
    have = set(Attachment.objects.filter(type=files.ENTRY, object_id=target.pk).values_list("file_id", flat=True))
    for a in _attached(source):
        if a.file_id in have or (a.inline and f"cid:{a.file.key}" not in (target.body or "")):
            continue
        Attachment.objects.create(object_id=target.pk, type=files.ENTRY, file_id=a.file_id, name=a.name,
                                  inline=a.inline, lang=None)


def _note(thread, staff, title: str, body: str) -> None:
    now = timezone.now()
    ThreadEntry.objects.create(
        thread=thread, pid_id=None, staff=staff, user=None, type=ThreadEntry.NOTE, flags=0, poster=actions._poster_name(staff),
        source="", title=title, body=body, format="html", ip_address="", created=now, updated=now)


def ticket_created(staff, entry_id: int, new: Ticket, first: ThreadEntry) -> None:
    """The files travel with the message, and both sides get a note naming the other."""
    entry, ticket, task = find(staff, entry_id)
    copy_files(entry, first)
    title = "Ticket Created From Thread Entry"
    kind, old = ("Ticket", ticket) if ticket else ("Task", task)
    route = "ticket" if ticket else "task"
    link = f'<a href="#/{route}/{old.pk}"><b>#{html.escape(old.number or "")}</b></a>' if ticket else \
        f"<b>#{html.escape(old.number or '')}</b>"
    _note(actions.thread_of(new), staff, title, f"This Ticket was created from {kind} {link}")
    back = f'Ticket <a href="#/ticket/{new.pk}"><b>#{html.escape(new.number)}</b></a><br/> Thread Entry: ' \
        f"{entry.created:%Y-%m-%d %H:%M}"
    _note(entry.thread, staff, title, back)


