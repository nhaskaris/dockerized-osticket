"""GET /tickets/{id}/relations: the people, family and tasks around a ticket (app_relations() of the old panel)."""

from osticket.models import Staff, Task, TaskCdata, Thread, Ticket, TicketCdata

from . import banlist
from . import permissions as perm
from .actions import FLAG_COMBINE, FLAG_LINKED, FLAG_PARENT, FLAG_SEPARATE, TASK_OPEN
from .create import _staff_perm
from .permissions import ticket_permissions

TASK_OVERDUE = 0x2


def merge_type(ticket: Ticket) -> str | None:
    for flag, name in ((FLAG_COMBINE, "combine"), (FLAG_SEPARATE, "separate"), (FLAG_LINKED, "link")):
        if ticket.flags & flag:
            return name
    return None


def _row(ticket: Ticket, kind: str | None) -> dict:
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    owner = ticket.user
    return {"id": ticket.pk, "number": ticket.number or "", "subject": (cdata.subject if cdata else "") or "",
            "user": owner.name if owner else "", "type": kind}


def _name(staff: Staff) -> str:
    return " ".join(filter(None, [staff.firstname, staff.lastname])) or staff.username


def payload(staff: Staff, ticket: Ticket) -> dict:
    from .ticket_views import collaborators  # a late import: ticket_views imports this module

    allowed = ticket_permissions(staff, ticket)
    kind = merge_type(ticket)
    family = {"type": kind if ticket.flags & (FLAG_PARENT) or ticket.ticket_pid_id else None, "parent": None, "children": []}
    if ticket.ticket_pid_id and (parent := Ticket.objects.filter(pk=ticket.ticket_pid_id).first()):
        family["parent"] = _row(parent, merge_type(parent))
    if ticket.flags & FLAG_PARENT:
        family["children"] = [_row(c, kind) for c in Ticket.objects.filter(ticket_pid=ticket.pk).order_by("sort", "pk")]
    tasks = []
    for task in Task.objects.filter(object_id=ticket.pk, object_type="T").order_by("pk"):
        title = TaskCdata.objects.filter(task=task).values_list("title", flat=True).first()
        assignee = None
        if task.staff_id and task.staff:
            assignee = _name(task.staff)
        elif task.team_id and task.team:
            assignee = task.team.name
        tasks.append({"id": task.pk, "number": task.number or "", "title": title or "", "open": bool(task.flags & TASK_OPEN),
                      "assignee": assignee, "due": task.duedate})
    owner = ticket.user
    address = owner.default_email.address if owner and owner.default_email else ""
    return {
        "collaborators": collaborators(ticket.pk) if Thread.objects.filter(object_id=ticket.pk, object_type="T").exists() else [],
        "family": family,
        "tasks": tasks,
        "banned": banlist.includes(address),
        "can": {
            "edit": perm.EDIT in allowed, "merge": perm.MERGE in allowed, "link": perm.LINK in allowed,
            "ban": _staff_perm(staff, "emails.banlist"),
            "overdue": bool(ticket.dept and ticket.dept.manager_id == staff.pk),
            "task": _staff_perm(staff, "task.create"),
        },
    }
