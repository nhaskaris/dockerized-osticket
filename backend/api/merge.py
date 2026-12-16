"""Merging and linking tickets (Ticket::merge(), Ticket::unlink()).

Covers the usual case: tickets that are not yet part of a merge or a link. A ticket that already is must be
unlinked first (answered with 422); the classic panel's re-parenting of existing groups is not ported.
"""

import json

from django.db import transaction
from django.utils import timezone

from osticket.models import (
    Staff,
    Thread,
    ThreadCollaborator,
    ThreadEntry,
    ThreadEntryMerge,
    ThreadReferral,
    Ticket,
    TicketStatus,
)

from . import actions
from . import permissions as perm
from .actions import FLAG_COMBINE, FLAG_LINKED, FLAG_PARENT, FLAG_SEPARATE, log_event, thread_of
from .permissions import ticket_permissions
from .problems import Problem

ENTRY_CHILD = 0x400
TYPE_FLAGS = {"separate": FLAG_SEPARATE, "combine": FLAG_COMBINE, "link": FLAG_LINKED}
ALL_TYPES = FLAG_SEPARATE | FLAG_COMBINE | FLAG_LINKED


def _set_type(ticket: Ticket, mode: str, *, parent: bool) -> None:
    ticket.flags = (ticket.flags & ~(ALL_TYPES | FLAG_PARENT)) | TYPE_FLAGS[mode] | (FLAG_PARENT if parent else 0)
    ticket.save()


def _in_relation(ticket: Ticket) -> bool:
    return bool(ticket.ticket_pid_id) or bool(ticket.flags & FLAG_PARENT)


def _label(ticket: Ticket) -> dict:
    return {"ticket": f"Ticket #{ticket.number}", "id": ticket.pk}


@transaction.atomic
def merge(parent: Ticket, numbers: list[str], mode: str, participants: str, close_status: TicketStatus | None,
          staff: Staff, lookup) -> None:
    """`lookup(ticket_id)` returns a visible ticket for the agent; `numbers` are the children's ticket numbers."""
    needed = perm.LINK if mode == "link" else perm.MERGE
    actions.require(ticket_permissions(staff, parent), needed)
    children: list[Ticket] = []
    for number in dict.fromkeys(n.strip() for n in numbers if n.strip()):
        found = Ticket.objects.filter(number=number).values_list("pk", flat=True).first()
        child = lookup(found) if found else None
        if child is None:
            raise Problem(422, "invalid", f"No ticket #{number}")
        if child.pk == parent.pk:
            continue
        actions.require(ticket_permissions(staff, child), needed)
        children.append(child)
    if not children:
        raise Problem(422, "invalid", "Select at least one ticket")
    for ticket in [parent, *children]:
        if _in_relation(ticket):
            raise Problem(422, "already-related", f"Ticket #{ticket.number} is already merged or linked; unlink it first")
    event = "linked" if mode == "link" else "merged"
    parent_thread = thread_of(parent)
    for index, child in enumerate(children, start=1):
        log_event(parent, staff, event, _label(child))
        log_event(child, staff, event, _label(parent))
        child.ticket_pid_id = parent.pk
        _set_type(parent, mode, parent=True)
        _set_type(child, mode, parent=False)
        if mode == "link":
            parent.sort, child.sort = 0, index
            parent.save()
            child.save()
        elif parent.dept_id != child.dept_id and child.dept:
            if not ThreadReferral.objects.filter(thread=parent_thread, object_id=child.dept_id, object_type="D").exists():
                ThreadReferral.objects.create(thread=parent_thread, object_id=child.dept_id, object_type="D", created=timezone.now())
            log_event(parent, staff, "referred", {"dept": child.dept_id})
        if mode != "link":
            _fold_thread(parent, child, parent_thread, participants, staff, close_status)


def _fold_thread(parent: Ticket, child: Ticket, parent_thread: Thread, participants: str, staff: Staff,
                 close_status: TicketStatus | None) -> None:
    now = timezone.now()
    if participants == "all":
        for collab in ThreadCollaborator.objects.filter(thread=thread_of(child)):
            if collab.user_id and collab.user_id != parent.user_id:
                _collaborate(parent, parent_thread, collab.user_id, now)
    if child.user_id and child.user_id != parent.user_id:
        _collaborate(parent, parent_thread, child.user_id, now)
    child_thread = thread_of(child)
    for entry in ThreadEntry.objects.filter(thread=child_thread):
        if not ThreadEntryMerge.objects.filter(thread_entry_id=entry.pk).exists():
            ThreadEntryMerge.objects.create(thread_entry=entry, data=json.dumps({"thread": child_thread.pk}))
        entry.flags |= ENTRY_CHILD
        entry.thread = parent_thread
        entry.save()
    child_thread.object_type = "C"
    child_thread.extra = json.dumps({"ticket_id": parent.pk, "number": child.number})
    child_thread.save()
    if close_status is not None:
        actions.set_status(child, close_status, staff, {perm.CLOSE}, force=True)


def _collaborate(parent: Ticket, thread: Thread, user_id: int, now) -> None:
    if not ThreadCollaborator.objects.filter(thread=thread, user_id=user_id).exists():
        ThreadCollaborator.objects.create(thread=thread, user_id=user_id, flags=3, role="M", created=now, updated=now)


@transaction.atomic
def unlink(ticket: Ticket, staff: Staff) -> None:
    """Ticket::unlink() for a link (a merged ticket cannot be undone this way, as in the classic panel)."""
    if not (ticket.ticket_pid_id or ticket.flags & FLAG_PARENT) or not ticket.flags & FLAG_LINKED:
        raise Problem(422, "not-linked", "This ticket is not linked to another")
    actions.require(ticket_permissions(staff, ticket), perm.LINK)
    parent = ticket if ticket.flags & FLAG_PARENT else Ticket.objects.get(pk=ticket.ticket_pid_id)
    children = list(Ticket.objects.filter(ticket_pid=parent.pk)) if ticket.flags & FLAG_PARENT else [ticket]
    for child in children:
        child.ticket_pid = None
        child.sort = 1
        child.flags &= ~FLAG_LINKED
        child.save()
        log_event(child, staff, "unlinked", _label(parent))
        log_event(parent, staff, "unlinked", _label(child))
    if not Ticket.objects.filter(ticket_pid=parent.pk).exists():
        parent.flags &= ~(FLAG_LINKED | FLAG_PARENT)
        parent.save()
