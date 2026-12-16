"""Which tickets an agent may see: the same rules as Staff::getTicketsVisibility() in the PHP code.

A ticket is visible when
  - it is open or closed and assigned to the agent or to one of the agent's teams, or
  - (unless the agent is limited to assigned tickets) it belongs to one of the agent's departments:
    the primary department, the extra ones, the ones they manage, and the sub-departments of those.
  - the ticket (or, for a merged ticket, its child conversation) was referred to the agent, to one of the agent's teams
    (also for agents limited to assigned tickets) or to one of the agent's departments (not for limited agents).
"""

from django.db.models import Q

from osticket.models import Department, StaffDeptAccess, TeamMember, Thread, ThreadReferral


def department_ids(staff) -> list[int]:
    roots = {staff.dept_id} if staff.dept_id else set()
    roots |= set(StaffDeptAccess.objects.filter(staff_id=staff.pk).values_list("dept_id", flat=True))
    q = Q(manager_id=staff.pk)
    for root in roots:
        q |= Q(path__contains=f"/{root}/")
    return list(Department.objects.filter(q).values_list("pk", flat=True))


def team_ids(staff) -> list[int]:
    return list(TeamMember.objects.filter(staff_id=staff.pk).values_list("team_id", flat=True))


def referred_to(kind: str, ids: list[int]) -> Q:
    """Tickets whose thread (or merged child thread) has a referral to one of these agents ("S"), teams ("E") or
    departments ("D")."""
    threads = ThreadReferral.objects.filter(object_type=kind, object_id__in=ids).values("thread_id")
    return Q(pk__in=Thread.objects.filter(pk__in=threads, object_type__in=("T", "C")).values("object_id"))


def visible_tickets(staff) -> Q:
    assigned = Q(staff_id=staff.pk) | referred_to("S", [staff.pk])
    if teams := team_ids(staff):
        assigned |= Q(team_id__in=teams) | referred_to("E", teams)
    visible = Q(status__state__in=("open", "closed")) & assigned
    if not staff.assigned_only and (depts := department_ids(staff)):
        visible |= Q(dept_id__in=depts) | referred_to("D", depts)
    return visible
