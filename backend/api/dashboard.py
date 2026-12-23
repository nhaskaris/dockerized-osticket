"""The agent dashboard (GET /dashboard, GET /dashboard/export): ticket activity over a period, performance numbers for the
last 7/30/90 days and the statistics tables. Ports OverviewReport (class.report.php) and DashStats (class.dashstats.php).

Differences from the PHP: the numbers come from the ORM (so they run on any database), the service and response times of
the tables are averaged per closed ticket (the PHP weights them by the number of replies), and event names are not
translated. The activity plot counts only the agent's departments (the PHP plot counts all of them).
"""

import calendar
import csv
import io
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Min, OuterRef, Q, Subquery
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import (
    Department,
    Event,
    HelpTopic,
    Staff,
    StaffDeptAccess,
    ThreadEntry,
    ThreadEvent,
    Ticket,
)

from . import content_i18n, create
from .exports import agent_name, delimiter, download, safe_cell
from .i18n import N_, current, formats
from .i18n.current import tr
from .problems import Problem
from .queues import help_desk_zone
from .visibility import department_ids

PERIODS = {"now": "Up to today", "+7 days": "One Week", "+14 days": "Two Weeks", "+1 month": "One Month", "+3 months": "One Quarter"}
RANGES = (7, 30, 90)
GROUPS = {"dept": "Department", "topic": "Topics", "staff": "Agent"}
HEADERS = [N_("Opened"), N_("Assigned"), N_("Overdue"), N_("Closed"), N_("Reopened"), N_("Deleted"), N_("Service Time"), N_("Response Time")]
KPIS = (("created", "Created"), ("closed", "Closed"), ("overdue", "Overdue"), ("reopened", "Reopened"))
DEPT_ACTIVE, DEPT_ARCHIVED, TOPIC_ACTIVE, TOPIC_ARCHIVED = 0x4, 0x8, 0x1, 0x2


def _status_suffix(flags: int, active: int, archived: int) -> str:
    return " - Archived" if flags & archived else "" if flags & active else " - Disabled"


def plus(moment: datetime, amount: int, unit: str) -> datetime:
    """strtotime("+N days|months"): months keep the day of the month, or the last day of a shorter month."""
    if unit.startswith("day"):
        return moment + timedelta(days=amount)
    month = moment.month - 1 + amount
    year, month = moment.year + month // 12, month % 12 + 1
    return moment.replace(year=year, month=month, day=min(moment.day, calendar.monthrange(year, month)[1]))


def _request():
    return (current.state() or {}).get("request")


class Report:
    """OverviewReport: the period (a start day and how long it lasts) and what happened in it."""

    def __init__(self, staff: Staff, start: str = "", period: str = "now"):
        self.staff, self.zone = staff, help_desk_zone()
        self.depts = department_ids(staff)
        self.period = period if period in PERIODS else "now"
        now = timezone.now()
        try:
            day = datetime.strptime(start.strip()[:10], "%Y-%m-%d") if start.strip() else None
        except ValueError:
            day = None
        self.start_day = day
        self.start = datetime.combine(day.date(), time.min, self.zone) if day else plus(now, -1, "month")
        if self.period == "now":
            self.stop = now
        else:
            amount, unit = self.period[1:].split()
            self.stop = self.start + (plus(now, int(amount), unit) - now)

    def events(self):
        return ThreadEvent.objects.filter(timestamp__range=(self.start, self.stop), annulled=0)

    def plot(self) -> dict:
        names = {e.pk: e.name for e in Event.objects.all()}
        in_window = self.events().filter(dept_id__in=self.depts)  # the PHP plot counts every department; this one does not
        shown = sorted({names[i] for i in in_window.filter(thread_type="T").values_list("event_id", flat=True).distinct() if i in names})
        counts: dict[tuple[str, str], int] = Counter()
        for stamp, event_id in in_window.values_list("timestamp", "event_id"):
            if event_id in names:
                counts[(stamp.astimezone(self.zone).date().isoformat(), names[event_id])] += 1
        days = sorted({d for d, _ in counts})
        return {
            "times": [int(datetime.combine(datetime.fromisoformat(d).date(), time.min, self.zone).timestamp()) for d in days],
            "series": {name: [counts.get((d, name), 0) for d in days] for name in shown},
        }

    def span(self) -> str:
        first, last = (formats.date(_request(), moment.astimezone(self.zone)) for moment in (self.start, self.stop))
        return f"{first} - {last} ({self.zone.key})"

    def can_see_agents(self) -> list[int]:
        managed = list(Department.objects.filter(manager_id=self.staff.pk).values_list("pk", flat=True))
        return managed + (self.depts if create._staff_perm(self.staff, "stats.agents") else [])

    def table(self, group: str) -> dict:
        if group not in GROUPS:
            raise Problem(404, "not-found", "Unknown group")
        label = {"dept": N_("Department"), "topic": N_("Help Topic"), "staff": N_("Agent")}[group]
        columns = [label, *HEADERS]
        base = self.events().filter(thread_type="T")
        key = {"dept": "dept_id", "topic": "topic_id", "staff": "staff_id"}[group]
        if group == "dept":
            base = base.filter(dept_id__in=self.depts)
        elif group == "topic":
            topics = HelpTopic.objects.filter(Q(dept_id__in=self.depts) | Q(dept=None) | Q(ispublic=1)).values_list("pk", flat=True)
            base = base.filter(dept_id__in=self.depts, topic_id__gt=0, topic_id__in=list(topics))
        else:
            allowed = Q(staff_id=self.staff.pk)
            if depts := self.can_see_agents():
                allowed |= Q(dept_id__in=depts)
            base = base.filter(staff_id__gt=0).filter(allowed)
        names = {e.pk: e.name for e in Event.objects.all()}
        count: dict[int, Counter] = defaultdict(Counter)
        for group_id, event_id in base.values_list(key, "event_id"):
            count[group_id][names.get(event_id)] += 1
        timing = self._timings(key, set(count))
        rows = []
        for group_id in sorted(count, key=lambda g: self._label(group, g).lower()):
            c = count[group_id]
            service, response = timing.get(group_id, ([], []))
            rows.append([self._label(group, group_id), c["created"], c["assigned"], c["overdue"], c["closed"], c["reopened"], c["deleted"],
                         formats.decimal(_request(), sum(service) / len(service) if service else 0),
                         formats.decimal(_request(), sum(response) / len(response) if response else 0)])
        return {"columns": columns, "data": rows}

    def _label(self, group: str, pk: int) -> str:
        if group == "dept":
            d = Department.objects.filter(pk=pk).first()
            return f"{content_i18n.dept_name(d)}{_status_suffix(d.flags, DEPT_ACTIVE, DEPT_ARCHIVED)}" if d else str(pk)
        if group == "topic":
            t = HelpTopic.objects.filter(pk=pk).first()
            return f"{content_i18n.topic_name(t)}{_status_suffix(t.flags or 0, TOPIC_ACTIVE, TOPIC_ARCHIVED)}" if t else str(pk)
        s = Staff.objects.filter(pk=pk).first()
        return agent_name(s) if s else str(pk)

    def _timings(self, key: str, groups: set[int]) -> dict[int, tuple[list[int], list[int]]]:
        """Per group: hours from creation to closing, and hours from a question to its reply, of tickets closed in the period."""
        out: dict[int, tuple[list[int], list[int]]] = {}
        names = dict(Event.objects.filter(name__in=("created", "closed")).values_list("name", "pk"))
        if len(names) < 2:
            return out
        closed = self.events().filter(thread_type="T", event_id=names["closed"])
        for ev in closed.values("thread_id", "timestamp", key):
            group_id = ev[key]
            if group_id not in groups:
                continue
            made = ThreadEvent.objects.filter(thread_id=ev["thread_id"], event_id=names["created"]).values_list("timestamp", flat=True).first()
            replies = list(ThreadEntry.objects.filter(thread_id=ev["thread_id"], type="R").select_related("pid"))
            if made is None or not replies:
                continue
            service, response = out.setdefault(group_id, ([], []))
            service.append(int((ev["timestamp"] - made).total_seconds() // 3600))
            response += [int((r.created - r.pid.created).total_seconds() // 3600) for r in replies if r.pid_id and r.pid]
        return out


class Numbers:
    """DashStats: figures for windows of days, limited to the agent's departments."""

    def __init__(self, staff: Staff):
        self.staff, self.depts = staff, department_ids(staff)
        self.now = timezone.now()
        self.tickets = Ticket.objects.filter(dept_id__in=self.depts)

    def window(self, field: str, days: int, off: int = 0) -> Q:
        return Q(**{f"{field}__gte": self.now - timedelta(days=days + off), f"{field}__lt": self.now - timedelta(days=off)})

    def first_reply(self):
        return Subquery(ThreadEntry.objects.filter(thread__object_type="T", thread__object_id=OuterRef("pk"), type="R")
                        .order_by().values("thread__object_id").annotate(m=Min("created")).values("m"))

    def response(self, tickets) -> int | None:
        avg = (tickets.annotate(first=self.first_reply()).filter(first__isnull=False)
               .aggregate(a=Avg(ExpressionWrapper(F("first") - F("created"), output_field=DurationField())))["a"])
        return None if avg is None else int(avg.total_seconds())

    def metrics(self, days: int, off: int = 0) -> dict:
        made = self.tickets.filter(self.window("created", days, off))
        with_due = made.filter(duedate__isnull=False)
        late = with_due.filter(Q(isoverdue=True) | Q(closed__isnull=False, closed__gt=F("duedate"))).count()
        total = with_due.count()
        closed = self.tickets.filter(self.window("closed", days, off)).count()
        reopened = (ThreadEvent.objects.filter(self.window("timestamp", days, off), event__name="reopened", dept_id__in=self.depts)
                    .values("thread_id").distinct().count())
        return {"created": made.count(), "closed": closed, "sla_total": total,
                "sla": round(100 * (total - late) / total, 1) if total else None,
                "resp": self.response(made), "reopen": round(100 * min(reopened, closed) / closed, 1) if closed else None}

    def by_status(self) -> list[dict]:
        rows = self.tickets.values("status__name", "status__state").annotate(n=Count("pk")).order_by("-n")
        return [{"name": r["status__name"], "state": r["status__state"], "n": r["n"]} for r in rows]

    def breaches_by_weekday(self, days: int) -> list[int]:
        out = [0] * 7
        for stamp in (ThreadEvent.objects.filter(self.window("timestamp", days), event__name="overdue", thread_type="T", dept_id__in=self.depts)
                      .values_list("timestamp", flat=True)):
            out[stamp.weekday()] += 1  # WEEKDAY(): Monday is 0, in database (UTC) time
        return out

    def by_source(self, days: int) -> list[dict]:
        rows = self.tickets.filter(self.window("created", days)).values("source").annotate(n=Count("pk")).order_by("-n")
        return [{"name": r["source"], "n": r["n"]} for r in rows]

    def agents(self, days: int) -> list[dict]:
        shared = StaffDeptAccess.objects.filter(dept_id__in=self.depts).values("staff_id")
        out = []
        for s in Staff.objects.filter(isactive=1).filter(Q(dept_id__in=self.depts) | Q(pk__in=shared)):
            mine = self.tickets.filter(staff_id=s.pk)
            replies = ThreadEntry.objects.filter(self.window("created", days), staff_id=s.pk, type="R", thread__object_type="T",
                                                 thread__object_id__in=self.tickets.values("pk")).count()
            out.append({"name": f"{s.firstname} {s.lastname}", "open": mine.filter(status__state="open").count(),
                        "closed": mine.filter(self.window("closed", days)).count(), "replies": replies,
                        "resp": self.response(mine.filter(self.window("created", days)))})
        return sorted(out, key=lambda a: (-a["closed"], -a["replies"], -a["open"]))


def report_of(request) -> Report:
    params = request.query_params
    return Report(request.user.staff, params.get("start", ""), params.get("period", "now"))


class Dashboard(APIView):
    """GET /dashboard?start=YYYY-MM-DD&period=now|+7 days|...&range=7|30|90"""

    def get(self, request):
        report = report_of(request)
        asked = request.query_params.get("range", "")
        days = int(asked) if asked.isdigit() and int(asked) in RANGES else 30
        plot = report.plot()
        kpis = []
        for key, label in KPIS:
            values = plot["series"].get(key, [])
            kpis.append({"key": key, "label": label, "total": sum(values), "last": values[-1] if values else 0, "values": values})
        numbers = Numbers(request.user.staff)
        weekdays = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        return Response({
            "start": report.start_day.strftime("%Y-%m-%d") if report.start_day else "", "period": report.period,
            "periods": [{"value": v, "label": label} for v, label in PERIODS.items()], "range": days, "span": report.span(),
            "kpis": kpis,
            "groups": [{"key": g, "label": label, "columns": t["columns"], "rows": t["data"]}
                       for g, label in GROUPS.items() for t in [report.table(g)]],
            "plot": plot, "cur": numbers.metrics(days), "prev": numbers.metrics(days, days),
            "statuses": numbers.by_status(), "weekday": [list(p) for p in zip(weekdays, numbers.breaches_by_weekday(days), strict=True)],
            "sources": numbers.by_source(days), "agents": numbers.agents(days),
        })


class DashboardExport(APIView):
    """GET /dashboard/export?group=dept|topic|staff&start=&period=: one statistics table as CSV."""

    def get(self, request):
        group = request.query_params.get("group", "dept")
        data = report_of(request).table(group)
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=delimiter(request))
        writer.writerow([safe_cell(tr(c)) for c in data["columns"]])
        for row in data["data"]:
            writer.writerow([safe_cell(c) for c in row])
        stamp = timezone.now().strftime("%Y%m%d")
        return download(f"stats-{group}-{stamp}.csv", "text/csv", ("\ufeff" + buffer.getvalue()).encode("utf-8"))
