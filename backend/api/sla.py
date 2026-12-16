"""Estimated due dates from an SLA plan: Ticket::getSLADueDate(), Sla::addGracePeriod(), BusinessHours::addWorkingHours().

The grace period is counted in working hours when a business-hours schedule applies: the department's, else the plan's,
else the help desk's default one. Without a schedule (or with one that has no entries) the hours are plain hours.
Entries repeat as in osTicket: once, daily, weekdays, weekends, weekly, monthly (day of month, or n-th weekday),
yearly; holiday calendars listed in the schedule's configuration are taken out of the working time. One difference: a
partly-closed holiday is subtracted exactly, where the PHP rounds."""

import calendar
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from osticket.models import Config, Schedule, ScheduleEntry, Ticket

SLA_ACTIVE = 0x1
BIZHRS = 0x1
MAX_DAYS = 1500  # how far ahead to look for working time before giving up


def _core(key: str, default: str = "") -> str:
    return Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first() or default


def _zone(schedule: Schedule) -> ZoneInfo:
    try:
        return ZoneInfo(schedule.timezone or _core("default_timezone", "UTC"))
    except Exception:  # an unknown zone name: fall back to UTC like a misconfigured install would
        return ZoneInfo("UTC")


def _nth_weekday(year: int, month: int, weekday: int, week: int) -> date | None:
    """weekday 1=Monday..7=Sunday; week 1..5 or -1 for the last."""
    days = [d for d in range(1, calendar.monthrange(year, month)[1] + 1) if date(year, month, d).isoweekday() == weekday]
    if week == -1:
        return date(year, month, days[-1])
    return date(year, month, days[week - 1]) if 0 < week <= len(days) else None


def occurs(entry: ScheduleEntry, day: date) -> bool:
    start = entry.starts_on
    if start and day < start:
        return False
    if entry.stops_on and datetime.combine(day, time()) > entry.stops_on.replace(tzinfo=None):
        return False
    repeats = entry.repeats
    if repeats == "never":
        return day == start
    if repeats == "daily":
        return True
    if repeats == "weekdays":
        return day.isoweekday() <= 5
    if repeats == "weekends":
        return day.isoweekday() > 5
    if repeats == "weekly":
        return day.isoweekday() == entry.day
    if repeats == "monthly":
        if not entry.week and (entry.day or 0) > 0:
            return day.day == entry.day
        return day == _nth_weekday(day.year, day.month, entry.day or 1, entry.week or 1)
    if repeats == "yearly":
        if day.month != entry.month:
            return False
        if (entry.week or 0) != 0:
            return day == _nth_weekday(day.year, day.month, entry.day or 1, entry.week)
        return day.day == entry.day
    return False


def _intervals(entries: list[ScheduleEntry], day: date) -> list[tuple[time, time]]:
    return sorted((e.starts_at, e.ends_at) for e in entries if e.starts_at and e.ends_at and occurs(e, day))


def _subtract(work: list[tuple[time, time]], off: list[tuple[time, time]]) -> list[tuple[time, time]]:
    for o_start, o_end in off:
        cut = []
        for w_start, w_end in work:
            if o_end <= w_start or o_start >= w_end:
                cut.append((w_start, w_end))
                continue
            if w_start < o_start:
                cut.append((w_start, o_start))
            if o_end < w_end:
                cut.append((o_end, w_end))
        work = cut
    return work


def holidays_of(schedule: Schedule) -> list[Schedule]:
    raw = Config.objects.filter(namespace=f"schedule.{schedule.pk}", key="configuration").values_list("value", flat=True).first()
    try:
        ids = json.loads(raw or "{}").get("holidays") or []
    except ValueError:
        ids = []
    return list(Schedule.objects.filter(pk__in=ids))


def add_working_hours(schedule: Schedule, start: datetime, hours: float) -> datetime | None:
    """None when the schedule has no entries (the caller then adds plain hours)."""
    entries = list(ScheduleEntry.objects.filter(schedule=schedule))
    if not entries:
        return None
    if not hours:
        return start
    holiday_entries = [e for h in holidays_of(schedule) for e in ScheduleEntry.objects.filter(schedule=h)]
    zone = _zone(schedule)
    now = start.astimezone(zone)
    remaining = hours * 3600
    day = now.date()
    for _ in range(MAX_DAYS):
        slots = _subtract(_intervals(entries, day), _intervals(holiday_entries, day))
        for s, e in slots:
            begin = datetime.combine(day, s, zone)
            end = datetime.combine(day, e, zone)
            begin = max(begin, now)
            if begin >= end:
                continue
            available = (end - begin).total_seconds()
            if remaining <= available:
                return (begin + timedelta(seconds=remaining)).astimezone(start.tzinfo)
            remaining -= available
        day += timedelta(days=1)
    return None


def due_date(ticket: Ticket, now: datetime | None = None) -> datetime | None:
    """Ticket::getSLADueDate(true): None without an active SLA plan."""
    sla = ticket.sla
    if sla is None or not sla.flags & SLA_ACTIVE:
        return None
    start = ticket.reopened or ticket.created or now or timezone.now()
    schedule = ticket.dept.schedule if ticket.dept and ticket.dept.schedule_id else None
    schedule = schedule or (sla.schedule if sla.schedule_id else None)
    if schedule is None and (default := int(_core("schedule_id", "0") or 0)):
        schedule = Schedule.objects.filter(pk=default).first()
    if schedule is not None and schedule.flags & BIZHRS:
        if (result := add_working_hours(schedule, start, sla.grace_period)) is not None:
            return result
    return start + timedelta(seconds=round(sla.grace_period * 3600))


def update_est_due_date(ticket: Ticket) -> None:
    """Ticket::updateEstDueDate(): an overdue flag is cleared (clearOverdue), then the date is worked out again."""
    from .actions import clear_overdue  # actions imports this module's callers; avoid a cycle at import time
    if ticket.isoverdue:
        clear_overdue(ticket)
    ticket.est_duedate = due_date(ticket)
    ticket.save()
