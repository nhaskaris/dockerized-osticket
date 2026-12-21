"""Ticket::checkOverdue(): the cron job that flags open tickets whose due date has passed as overdue and sends the alert."""

import logging

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from osticket.models import Ticket

from . import actions
from .hooks import after_commit
from .mail.notices import system_actor

log = logging.getLogger("api.overdue")
BATCH = 100  # as the PHP: a run takes at most 100 tickets, the next run takes the rest


def late_tickets(now, limit: int = BATCH) -> list[Ticket]:
    """Open tickets not flagged yet whose own due date (or, without one, the SLA date) is in the past."""
    own_date = Q(duedate__isnull=False, duedate__lt=now)
    sla_date = Q(duedate__isnull=True, est_duedate__isnull=False, est_duedate__lt=now)
    found = Ticket.objects.filter(isoverdue=False, status__state="open").filter(own_date | sla_date)
    return list(found.select_related("status", "dept", "dept__manager", "staff", "team", "sla", "user", "user__default_email")
                .order_by("pk")[:limit])


def flag(ticket: Ticket) -> bool:
    """Ticket::markOverdue(): False when another run flagged it first, or it is not open any more."""
    from .mail import alerts  # late: the mail package imports the modules that call this one

    system = system_actor()
    with transaction.atomic():
        now = timezone.now()
        changed = Ticket.objects.filter(pk=ticket.pk, isoverdue=False, status__state="open").update(isoverdue=True, updated=now)
        if not changed:
            return False
        ticket.isoverdue, ticket.updated = True, now
        actions.log_event(ticket, system, "overdue")
        after_commit(lambda: alerts.overdue(ticket, system))
    return True


def run() -> int:
    """One pass: returns how many tickets were flagged. A ticket that fails is logged and left for the next pass."""
    flagged = 0
    for ticket in late_tickets(timezone.now()):
        try:
            flagged += flag(ticket)
        except Exception:  # noqa: BLE001 - one broken ticket must not stop the others
            log.exception("could not flag ticket %s overdue", ticket.pk)
    return flagged
