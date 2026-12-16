"""Which tickets an agent may see: the same rules as Staff::getTicketsVisibility() in the PHP code.

A ticket is visible when
  - it is open or closed and assigned to the agent or to one of the agent's teams, or
  - (unless the agent is limited to assigned tickets) it belongs to one of the agent's departments:
    the primary department, the extra ones, the ones they manage, and the sub-departments of those.
The PHP also shows tickets another agent or team referred to someone; that part is not implemented here yet,
so this can only show less than the old panel, never more.
"""

from django.db.models import Q

from osticket.models import Department, StaffDeptAccess, TeamMember


def department_ids(staff) -> list[int]:
    roots = {staff.dept_id} if staff.dept_id else set()
    roots |= set(StaffDeptAccess.objects.filter(staff_id=staff.pk).values_list("dept_id", flat=True))
    q = Q(manager_id=staff.pk)
    for root in roots:
        q |= Q(path__contains=f"/{root}/")
    return list(Department.objects.filter(q).values_list("pk", flat=True))


def team_ids(staff) -> list[int]:
    return list(TeamMember.objects.filter(staff_id=staff.pk).values_list("team_id", flat=True))


def visible_tickets(staff) -> Q:
    assigned = Q(staff_id=staff.pk)
    if teams := team_ids(staff):
        assigned |= Q(team_id__in=teams)
    visible = Q(status__state__in=("open", "closed")) & assigned
    if not staff.assigned_only and (depts := department_ids(staff)):
        visible |= Q(dept_id__in=depts)
    return visible
