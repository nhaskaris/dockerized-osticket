"""What an agent may do with a ticket: osTicket's roles, as Staff::getRole() and Ticket::getRole() resolve them.

An agent has a primary role (for the primary department), an optional role per extra department, and, for a ticket
assigned to them (or to their team) in another department, the primary role again unless the agent's
"def_assn_role" setting switches that off. Anything else gets the "create only" role.
"""

import json

from osticket.models import StaffDeptAccess, TeamMember

REPLY = "ticket.reply"
CLOSE = "ticket.close"
ASSIGN = "ticket.assign"
EDIT = "ticket.edit"
TRANSFER = "ticket.transfer"
DELETE = "ticket.delete"
CREATE = "ticket.create"
MERGE = "ticket.merge"
LINK = "ticket.link"


def _perms(role) -> set[str]:
    if role is None or not role.permissions:
        return set()
    try:
        data = json.loads(role.permissions)
    except ValueError:
        return set()
    return {k for k, v in data.items() if v} if isinstance(data, dict) else set()


def _uses_primary_role_on_assignment(staff) -> bool:
    try:
        extra = json.loads(staff.extra) if staff.extra else {}
    except ValueError:
        return True
    return bool(extra.get("def_assn_role", True)) if isinstance(extra, dict) else True


def is_assigned_to(staff, ticket) -> bool:
    """Ticket::isAssigned($staff): open, and assigned to the agent or to a team the agent is in."""
    if not ticket.status or ticket.status.state != "open":
        return False
    if ticket.staff_id == staff.pk:
        return True
    return bool(ticket.team_id) and TeamMember.objects.filter(team_id=ticket.team_id, staff_id=staff.pk).exists()


def ticket_permissions(staff, ticket) -> set[str]:
    roles = {staff.dept_id: staff.role}
    for access in StaffDeptAccess.objects.filter(staff_id=staff.pk).select_related("role"):
        roles[access.dept_id] = access.role
    role = roles.get(ticket.dept_id)
    if role is None and is_assigned_to(staff, ticket) and _uses_primary_role_on_assignment(staff):
        role = staff.role
    return _perms(role) if role is not None else {CREATE}
