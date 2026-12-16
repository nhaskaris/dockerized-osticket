"""The edit lock on a ticket (Ticket::acquireLock(), releaseLock(), Lock): one agent writes at a time."""

import secrets
import string
from datetime import timedelta

from django.utils import timezone

from osticket.models import Config, Lock, Ticket

MODE_DISABLED, MODE_ON_VIEW, MODE_ON_ACTIVITY = 0, 1, 2


def _core(key: str, default: str = "0") -> str:
    return Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first() or default


def minutes() -> int:
    return int(_core("autolock_minutes") or 0)


def mode() -> int:
    return int(_core("ticket_lock", "2") or 0)


def enabled() -> bool:
    return mode() != MODE_DISABLED and minutes() > 0


def current(ticket: Ticket) -> Lock | None:
    lock = ticket.lock
    return lock if lock and lock.expire and lock.expire > timezone.now() else None


def acquire(ticket: Ticket, staff) -> Lock | None:
    """The agent's lock (new or renewed), or None when somebody else holds it or locking is off."""
    if not enabled():
        return None
    now = timezone.now()
    expire = now + timedelta(minutes=minutes())
    if lock := current(ticket):
        if lock.staff_id != staff.pk:
            return None
        lock.expire = expire
        lock.save()
        return lock
    code = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(10))
    lock = Lock.objects.create(staff=staff, expire=expire, code=code, created=now)
    ticket.lock = lock
    ticket.save()
    return lock


def release(ticket: Ticket, staff) -> None:
    if (lock := current(ticket)) and lock.staff_id == staff.pk:
        lock.delete()
        ticket.lock = None
        ticket.save()


def info(ticket: Ticket, staff) -> dict | None:
    """What the ticket page shows: who holds the lock; opening a ticket takes it in the "on view" mode."""
    if not enabled():
        return None
    lock = current(ticket)
    if lock is None and mode() == MODE_ON_VIEW:
        lock = acquire(ticket, staff)
    if lock is None:
        return None
    holder = lock.staff
    return {"mine": lock.staff_id == staff.pk,
            "by": " ".join(filter(None, [holder.firstname, holder.lastname])) if holder else "",
            "expires": lock.expire}
