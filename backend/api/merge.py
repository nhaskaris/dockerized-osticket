"""Merging and linking tickets (Ticket::merge(), Ticket::unlink()).

Also re-organises existing groups, as Ticket::manageMerge() does:
  - more tickets can be added to a group's parent (the group takes the new mode),
  - the mode of a merged group can be switched between combine and separate (send no tickets),
  - a link group can be turned into a merge (its children are carried over),
  - a ticket linked to another parent is moved to this one.
A merged child (its conversation is folded into the parent) cannot be moved or turned back into a link: 422.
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
    group, was_link = _group(parent)
    if parent.ticket_pid_id:
        raise Problem(422, "already-related", f"Ticket #{parent.number} is a child of another ticket; unlink it first")
    if group and was_link != (mode == "link"):
        if not was_link:
            raise Problem(422, "already-related", "A merged group cannot be turned into links")
        # link -> merge: the old children come along, the links are dissolved first
        children = group + [c for c in children if c.pk not in {g.pk for g in group}]
        for old in group:
            _detach(old, parent, staff)
        group = []
    carried = {c.pk for c in group}
    fresh_children = [c for c in children if c.pk not in carried]
    for child in fresh_children:
        if child.flags & FLAG_PARENT:
            raise Problem(422, "already-related", f"Ticket #{child.number} has tickets of its own; unlink it first")
        if child.ticket_pid_id:
            if child.flags & FLAG_LINKED:  # moving a linked ticket to this parent
                _detach(child, Ticket.objects.get(pk=child.ticket_pid_id), staff)
            else:
                raise Problem(422, "already-related", f"Ticket #{child.number} is merged into another ticket")
    if not fresh_children and not group:
        raise Problem(422, "invalid", "Select at least one ticket")
    event = "linked" if mode == "link" else "merged"
    parent_thread = thread_of(parent)
    start = max([c.sort for c in group] + [0]) + 1
    for index, child in enumerate(fresh_children, start=start):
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
    for old in group:  # an existing group takes the (possibly new) combine/separate type
        _set_type(old, mode, parent=False)
    _set_type(parent, mode, parent=True)


def _group(parent: Ticket) -> tuple[list[Ticket], bool]:
    """The children of a group parent, and whether it is a link group."""
    if not parent.flags & FLAG_PARENT:
        return [], False
    return list(Ticket.objects.filter(ticket_pid=parent.pk)), bool(parent.flags & FLAG_LINKED)


def _detach(child: Ticket, parent: Ticket, staff: Staff) -> None:
    """Take one linked ticket out of its group; the parent stops being one when it has no children left."""
    child.ticket_pid = None
    child.sort = 1
    child.flags &= ~FLAG_LINKED
    child.save()
    log_event(child, staff, "unlinked", _label(parent))
    log_event(parent, staff, "unlinked", _label(child))
    parent = Ticket.objects.get(pk=parent.pk)
    if not Ticket.objects.filter(ticket_pid=parent.pk).exists():
        parent.flags &= ~(FLAG_LINKED | FLAG_PARENT)
        parent.save()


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
        _detach(child, parent, staff)
