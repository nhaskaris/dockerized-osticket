"""Queues, saved searches and the ticket search behind them.

osTicket stores a queue as a row of `queue` whose `config` column holds its criteria: a list of
[field, method, value] triples, for example ["status__state", "includes", {"open": "Open"}]. Sub-queues inherit the
criteria of their parent. A saved search is the same thing owned by one agent. This module turns the criteria into
a Django filter, so a queue, a saved search and the advanced search of the ticket list all use one code path.

Criteria this module does not know (dates typed into custom fields, related-record columns, ...) are never guessed:
the queue is still listed, but asking for its tickets answers 422 and its count is null.
"""

import calendar
import html
import json
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.db import transaction
from django.db.models import Case, Count, Exists, F, IntegerField, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Cast, Coalesce
from django.db.models.lookups import Exact, GreaterThan, LessThan
from django.utils import timezone
from rest_framework import serializers

from osticket.models import (
    Attachment,
    Config,
    Department,
    FormEntry,
    FormField,
    HelpTopic,
    Organization,
    Queue,
    QueueColumns,
    QueueConfig,
    QueueExport,
    QueueSort,
    QueueSorts,
    Staff,
    Task,
    Team,
    Thread,
    ThreadCollaborator,
    ThreadEntry,
    ThreadEvent,
    Ticket,
    TicketPriority,
    TicketStatus,
    User,
    UserEmail,
)

from . import content_i18n
from .i18n import N_
from .i18n.current import say, tr
from .problems import Problem
from .visibility import team_ids, visible_tickets

FLAG_PUBLIC = 0x1  # shows up in everyone's saved searches
FLAG_QUEUE = 0x2  # shows up in the queue navigation
FLAG_DISABLED = 0x4
FLAG_INHERIT_CRITERIA = 0x8
FLAG_INHERIT_COLUMNS = 0x10
FLAG_INHERIT_DEF_SORT = 0x40
FLAG_INHERIT_EXPORT = 0x80
TICKET_LINKED = 0x8  # Ticket::FLAG_LINKED: a linked child still shows in the queues
TICKET_MERGED = 0x1 | 0x2  # combined or separate threads
ENTRY_HIDDEN = 0x4

# the line osTicket's own queues carry under their name (queue ids of a standard install)
HINTS = {1: N_("All open tickets"), 3: N_("Waiting for the customer"), 4: N_("Past their due date"),
         5: N_("Assigned to you or your teams"), 6: N_("Assigned to you"), 7: N_("Assigned to your teams"), 8: N_("Resolved and closed")}

PERIODS = {"td": "Today", "yd": "Yesterday", "tw": "This Week", "tm": "This Month", "tq": "This Quarter",
           "ty": "This Year", "lw": "Last Week", "lm": "Last Month", "lq": "Last Quarter", "ly": "Last Year"}

COUNTS_SECONDS = 30  # osTicket caches the numbers next to the queues for 5 minutes; each worker here keeps them 30 s


class Unsupported(Exception):
    """A criterion this module cannot evaluate."""


# ---------------------------------------------------------------------------------------------- the queues an agent has

def _bits(qs):
    return qs.annotate(is_public=F("flags").bitand(FLAG_PUBLIC), is_queue=F("flags").bitand(FLAG_QUEUE),
                       is_disabled=F("flags").bitand(FLAG_DISABLED))


def available(staff) -> list[Queue]:
    """The queues the agent navigates by (public ones and the agent's own), not the disabled ones."""
    qs = _bits(Queue.objects.all()).filter(
        Q(staff_id=0, is_public__gt=0) | Q(is_queue__gt=0) | Q(staff_id=staff.pk), is_disabled=0)
    return sorted(qs, key=lambda q: (q.parent_id or 0, q.sort or 999, q.title or ""))


def display_title(queue: Queue) -> str:
    return html.unescape(queue.title or "")  # titles are stored as HTML, like the PHP panel writes them


def tree(staff) -> list[dict]:
    rows = available(staff)
    children: dict[int, list[Queue]] = {}
    for q in rows:
        children.setdefault(q.parent_id or 0, []).append(q)

    def node(q: Queue) -> dict:
        private = not q.flags & FLAG_QUEUE and bool(q.staff_id)
        return {"id": q.pk, "name": display_title(q), "hint": "" if private else tr(HINTS.get(q.pk, "")), "private": private,
                "children": [node(c) for c in children.get(q.pk, [])]}

    return [node(q) for q in children.get(0, []) if q.flags & FLAG_QUEUE]


def saved_searches(staff) -> list[dict]:
    rows = _bits(Queue.objects.filter(staff_id=staff.pk)).filter(is_queue=0).order_by("title")
    return [{"id": q.pk, "name": display_title(q)} for q in rows]


def find(staff, queue_id: int) -> Queue:
    queue = next((q for q in available(staff) if q.pk == queue_id), None)
    if queue is None:
        raise Problem(404, "not-found", "No such queue")
    return queue


# ----------------------------------------------------------------------------------------------------------- criteria

def _own_criteria(queue: Queue) -> list:
    try:
        data = json.loads(queue.config) if queue.config else {}
    except ValueError:
        raise Unsupported("unreadable configuration") from None
    # the built-in queues store the bare list
    items = data.get("criteria", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise Unsupported("unreadable configuration")
    return items


def criteria_of(queue: Queue, everything: dict[int, Queue]) -> list:
    """The queue's criteria, after those it inherits from its parents."""
    inherited = []
    parent = everything.get(queue.parent_id or 0)
    if queue.flags & FLAG_INHERIT_CRITERIA and parent is not None and parent.pk != queue.pk:
        inherited = criteria_of(parent, everything)
    return inherited + _own_criteria(queue)


def period_bounds(code: str, today: date) -> tuple[date, date]:
    """Misc::date_range(): the first and last day of a named period, in the help desk's time zone."""
    def month(y: int, m: int) -> tuple[date, date]:
        return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])

    def back(y: int, m: int, n: int) -> tuple[int, int]:
        index = y * 12 + (m - 1) - n
        return index // 12, index % 12 + 1

    def quarter(y: int, m: int) -> tuple[date, date]:
        first = date(y, m, 1)
        return first, month(*back(y, m, -2))[1]

    y, m = today.year, today.month
    if code == "td":
        return today, today
    if code == "yd":
        return today - timedelta(1), today - timedelta(1)
    if code == "tw":
        start = today - timedelta(today.weekday())
        return start, start + timedelta(6)
    if code == "tm":
        return month(y, m)
    if code == "tq":
        return quarter(y, m - (m - 1) % 3)
    if code == "ty":
        return date(y, 1, 1), date(y, 12, 31)
    if code == "lw":
        week_ago = today - timedelta(7)
        start = week_ago - timedelta(week_ago.weekday() or 7)  # "last monday": strictly before, as PHP does
        return start, start + timedelta(6)
    if code == "lm":
        return month(*back(y, m, 1))
    if code == "lq":
        return quarter(*back(y, m - (m - 1) % 3, 3))
    if code == "ly":
        return date(y - 1, 1, 1), date(y - 1, 12, 31)
    raise Unsupported(f"period {code}")


def help_desk_zone() -> ZoneInfo:
    name = Config.objects.filter(namespace="core", key="default_timezone").values_list("value", flat=True).first()
    try:
        return ZoneInfo(name or "UTC")
    except (KeyError, ValueError):
        return ZoneInfo("UTC")


def _period_q(field: str, code: str) -> Q:
    zone = help_desk_zone()
    first, last = period_bounds(code, timezone.now().astimezone(zone).date())
    return Q(**{f"{field}__range": (datetime.combine(first, time.min, zone), datetime.combine(last, time(23, 59, 59), zone))})


def _members(value) -> list[str]:
    if not isinstance(value, dict):
        raise Unsupported("a list of choices was expected")
    return [str(k) for k in value]


def _words(text: str) -> Q:
    """Every word (or "quoted phrase") must appear somewhere: number, subject, requester, organisation, a custom
    field or the conversation. keyword_rank() orders the results."""
    q = Q()
    for phrase, word in re.findall(r'"([^"]+)"|([^\s"]+)', str(text)):
        word = phrase or word
        hits = ThreadEntry.objects.filter(Q(body__icontains=word) | Q(title__icontains=word)).values("thread_id")
        threads = Thread.objects.filter(object_type="T", pk__in=hits).values("object_id")
        answers = FormEntry.objects.filter(object_type="T", values__value__icontains=word).values("object_id")
        q &= (Q(number__icontains=word) | Q(cdata__subject__icontains=word) | Q(user__name__icontains=word)
              | Q(user__org__name__icontains=word)
              | Q(user__pk__in=UserEmail.objects.filter(address__icontains=word).values("user_id"))
              | Q(pk__in=threads) | Q(pk__in=answers))
    return q


def keyword_rank(text: str, entry_types: tuple[str, ...] = ("M", "R", "N")):
    """How good a match each ticket is: the number counts most, then the subject, the requester and the conversation."""
    words = [phrase or word for phrase, word in re.findall(r'"([^"]+)"|([^\s"]+)', str(text))][:10]
    total = Value(0)
    for word in words:
        entries = ThreadEntry.objects.filter(Q(body__icontains=word) | Q(title__icontains=word), type__in=entry_types,
                                             thread__object_type="T", thread__object_id=OuterRef("pk"))
        for condition, weight in ((Q(number__iexact=word), 100), (Q(number__istartswith=word), 40),
                                  (Q(cdata__subject__icontains=word), 20), (Q(user__name__icontains=word), 10),
                                  (Exists(entries), 5)):
            total += Case(When(condition, then=Value(weight)), default=Value(0), output_field=IntegerField())
    return total


def keywords_of(staff, queue: Queue) -> str:
    everything = {q.pk: q for q in available(staff)}
    return next((str(c[2]) for c in criteria_of(queue, everything)
                 if isinstance(c, (list, tuple)) and len(c) == 3 and c[0] == ":keywords"), "")


def _text(column: str, method: str, value) -> Q:
    empty = Q(**{f"{column}__isnull": True}) | Q(**{column: ""})
    if method in ("set", "nset"):
        return ~empty if method == "set" else empty
    if method in ("equal", "nequal"):
        q = Q(**{f"{column}__iexact": str(value)})
        return ~q if method == "nequal" else q
    if method == "contains":
        return Q(**{f"{column}__icontains": str(value)})
    if method == "match":
        return Q(**{f"{column}__iregex": _pattern(value)})
    raise Unsupported(f"{column} {method}")


def _pattern(value) -> str:
    """osTicket stores a PCRE such as /printer|scanner/i; the database takes the expression inside."""
    text = str(value)
    if found := re.fullmatch(r"/(.*)/[imsxu]*", text, re.DOTALL):
        text = found.group(1)
    try:
        re.compile(text)
    except re.error:
        raise Unsupported("regular expression") from None
    return text


SPANS = {"m": 30 * 24 * 60, "w": 7 * 24 * 60, "d": 24 * 60, "h": 60, "i": 1}  # minutes


def _date(column: str, method: str, value, convert=lambda moment: moment) -> Q:
    zone, now = help_desk_zone(), timezone.now()

    def day(text) -> datetime:
        try:
            return datetime.combine(date.fromisoformat(str(text)[:10]), time.min, zone)
        except ValueError:
            raise Unsupported(f"date {text}") from None

    if method in ("set", "nset"):
        return Q(**{f"{column}__isnull": method == "nset"})
    if method == "period" and value in PERIODS:
        first, last = period_bounds(value, now.astimezone(zone).date())
        return Q(**{f"{column}__range": (convert(datetime.combine(first, time.min, zone)),
                                          convert(datetime.combine(last, time(23, 59, 59), zone)))})
    if method in ("equal", "nequal"):
        q = Q(**{f"{column}__gte": convert(day(value)), f"{column}__lt": convert(day(value) + timedelta(1))})
        return ~q if method == "nequal" else q
    if method in ("before", "past"):
        return Q(**{f"{column}__lt": convert(now if method == "past" else day(value))})
    if method in ("after", "future"):
        return Q(**{f"{column}__gte": convert(now if method == "future" else day(value))})
    if method == "between" and isinstance(value, dict):
        end = day(value.get("right")) + timedelta(days=1, seconds=-1)
        return Q(**{f"{column}__range": (convert(day(value.get("left"))), convert(end))})
    if method in ("ndaysago", "ndays", "distpast", "distfut") and isinstance(value, dict):
        try:
            span = timedelta(minutes=int(value["until"]) * SPANS.get(value.get("int") or "d", SPANS["d"]))
            edges = {"ndaysago": {"range": (now - span, now)}, "ndays": {"range": (now, now + span)},
                     "distpast": {"lte": now - span}, "distfut": {"gte": now + span}}[method]
        except (KeyError, TypeError, ValueError, OverflowError):
            raise Unsupported(f"{column} {method}") from None
        return Q(**{f"{column}__{lookup}": edge for lookup, edge in ((k, tuple(map(convert, v)) if isinstance(v, tuple) else convert(v))
                                                                     for k, v in edges.items())})
    raise Unsupported(f"{column} {method}")


def _stored_date(moment: datetime) -> str:
    """Date fields are kept as text ("2026-12-01 09:30:00 EET", or the day alone), which sorts like the moment."""
    local = moment.astimezone(help_desk_zone())
    return local.strftime("%Y-%m-%d" if local.time() == time.min else "%Y-%m-%d %H:%M:%S")


def _date_field(having, method: str, value) -> Q:
    filled = having(Q(values__value__gt=""))
    if method in ("set", "nset"):
        return filled if method == "set" else ~filled
    if method == "nequal":  # "not on that day" still means there is a date
        return filled & ~_date_field(having, "equal", value)
    matched = _date("values__value", method, value, _stored_date)
    return having(matched & Q(values__value__gt=""))


def custom_field(name: str, form_type: str = "T") -> FormField | None:
    """The field of the record's own form, or of an added one, that a criterion or column path names, if it is one."""
    if found := re.fullmatch(r"entries__answers!(\d+)__value", name):
        return FormField.objects.filter(pk=int(found.group(1)), form__type__in=(form_type, "G")).first()
    if not name.startswith("cdata__"):
        return None
    short = name.removeprefix("cdata__")
    fields = FormField.objects.filter(form__type=form_type)
    if found := re.fullmatch(r"field_(\d+)", short):
        return fields.filter(pk=int(found.group(1))).first()
    return fields.filter(name=short).first()


def _custom(field: FormField, method: str, value, object_type: str = "T") -> Q:
    if field.type in ("file", "thread"):
        raise Unsupported(f"{field.type} field")
    answers = FormEntry.objects.filter(object_type=object_type, values__field_id=field.pk)

    def having(q: Q) -> Q:
        return Q(pk__in=answers.filter(q).values("object_id"))

    if field.type == "datetime":
        return _date_field(having, method, value)

    empty = (Q(values__value__isnull=True) | Q(values__value="")) & Q(values__value_id__isnull=True)
    if method in ("set", "nset"):
        ticked = having(Q(values__value="1") if field.type == "bool" else ~empty)
        return ticked if method == "set" else ~ticked
    if method in ("includes", "!includes"):
        any_of = Q(pk__in=[])
        for key in _members(value):
            any_of |= Q(values__value__regex=rf'[{{,]"{re.escape(key)}":') | Q(values__value=key)
            if key.isdigit():
                any_of |= Q(values__value_id=int(key))
        return ~having(any_of) if method == "!includes" else having(any_of)
    if method == "nequal":
        return ~having(Q(values__value__iexact=str(value)))
    if method == "equal":
        return having(Q(values__value__iexact=str(value)))
    if method == "contains":
        return having(Q(values__value__icontains=str(value)))
    if method == "match":
        return having(Q(values__value__iregex=_pattern(value)))
    raise Unsupported(f"field {method}")


def _assignee(staff, method: str, value) -> Q:
    if method in ("assigned", "!assigned"):
        none = Q(team_id=0, staff_id=0)
        return ~none if method == "assigned" else none
    if method not in ("includes", "!includes"):
        raise Unsupported(f"assignee {method}")
    agents, teams = [], []
    for key in _members(value):
        if key[0] == "M":
            agents.append(staff.pk)
        elif key[0] == "s" and key[1:].isdigit():
            agents.append(int(key[1:]))
        elif key[0] == "T":
            teams += team_ids(staff)
        elif key[0] == "t" and key[1:].isdigit():
            teams.append(int(key[1:]))
    wanted = Q(pk__in=[])
    if teams:
        wanted = Q(team_id__in=teams)
    if agents:
        wanted = (wanted | Q(staff_id__in=agents)) if teams else Q(staff_id__in=agents)
    return ~wanted if method == "!includes" else wanted


CHOICES = {"status__id": "status_id", "dept_id": "dept_id", "topic_id": "topic_id", "staff_id": "staff_id",
           "team_id": "team_id", "source": "source", "priority": "cdata__priority", "cdata__priority": "cdata__priority",
           "status__state": "status__state", "sla_id": "sla_id"}
INTEGERS = {"status_id", "dept_id", "topic_id", "staff_id", "team_id", "sla_id"}
FLAGS = {"isoverdue": "isoverdue", "isanswered": "isanswered"}
DATES = {"created": "created", "lastupdate": "lastupdate", "closed": "closed", "duedate": "duedate",
         "est_duedate": "est_duedate", "reopened": "reopened"}
TEXTS = {"number": "number", "cdata__subject": "cdata__subject", "ip_address": "ip_address"}
BITS = {"merged": TICKET_MERGED, "linked": TICKET_LINKED}


# the records a ticket points at, and theirs, as osTicket's queue editor offers them
RELATIONS = {
    Ticket: {"user": ("user_id", User), "dept": ("dept_id", Department), "topic": ("topic_id", HelpTopic),
             "staff": ("staff_id", Staff)},
    User: {"org": ("org_id", Organization)},
    Department: {"manager": ("manager_id", Staff)},
    Staff: {"dept": ("dept_id", Department)},
    HelpTopic: {"dept": ("dept_id", Department)},
}
RELATED_TEXTS = {User: {"name": "name"}, Organization: {"name": "name"}, Department: {"name": "name"},
                 HelpTopic: {"topic": "topic"}, Staff: {"email": "email"}}
OWN_FORMS = {User: "U", Organization: "O"}
NEGATIONS = {"nequal": "equal", "nset": "set", "!includes": "includes"}


def _related(staff, model, path: list[str], method: str, value) -> Q:
    """A filter on `model` rows for a column of the row itself or of one it points at."""
    name = "__".join(path)
    if path[0] in RELATIONS.get(model, {}) and len(path) > 1:
        column, target = RELATIONS[model][path[0]]
        return Q(**{f"{column}__in": target.objects.filter(_related(staff, target, path[1:], method, value)).values("pk")})
    if column := RELATED_TEXTS.get(model, {}).get(name):
        return _text(column, method, value)
    if model is User and name == "emails__address":
        return Q(pk__in=UserEmail.objects.filter(_text("address", method, value)).values("user_id"))
    if model is Department and name == "manager":
        if method == "set":
            return Q(manager_id__gt=0)
        if method != "includes":
            raise Unsupported(f"{name} {method}")
        agents = [staff.pk if key == "M" else int(key.removeprefix("s"))
                  for key in _members(value) if key == "M" or key.removeprefix("s").isdigit()]
        return Q(manager_id__in=agents)
    if (letter := OWN_FORMS.get(model)) and (field := custom_field(name, letter)):
        return _custom(field, method, value, letter)
    raise Unsupported(f"{name} {method}")


def _per_ticket(rows, column: str):
    """How many of `rows` belong to the ticket of the outer query."""
    return Coalesce(Subquery(rows.values(column).annotate(n=Count("pk")).values("n"), output_field=IntegerField()), Value(0))


def _thread_rows(model, **filters):
    return model.objects.filter(thread__object_type="T", thread__object_id=OuterRef("pk"), **filters)


def _attachment_count():
    entries = ThreadEntry.objects.filter(thread__object_type="T", thread__object_id=OuterRef(OuterRef("pk"))).values("pk")
    rows = Attachment.objects.filter(type="H", inline=0, object_id__in=entries).annotate(one=Value(1))
    return Coalesce(Subquery(rows.values("one").annotate(n=Count("pk")).values("n"), output_field=IntegerField()), Value(0))


COUNTS = {
    "thread_count": lambda: _per_ticket(_thread_rows(ThreadEntry).annotate(hidden=F("flags").bitand(ENTRY_HIDDEN)).filter(hidden=0),
                                        "thread_id"),
    "reopen_count": lambda: _per_ticket(_thread_rows(ThreadEvent, annulled=0, event__name="reopened"), "thread_id"),
    "collaborator_count": lambda: _per_ticket(_thread_rows(ThreadCollaborator), "thread_id"),
    "task_count": lambda: _per_ticket(Task.objects.filter(object_type="T", object_id=OuterRef("pk")), "object_id"),
    "attachment_count": _attachment_count,
}


def _count(rows, method: str, value) -> Q:
    lookups = {"equal": Exact, "greater": GreaterThan, "less": LessThan}
    if method not in lookups or not str(value).strip().isdigit():
        raise Unsupported(f"count {method}")
    return Q(lookups[method](rows(), int(str(value).strip())))


def criterion_q(staff, name: str, method: str | None, value) -> Q:
    if name == ":keywords":
        return _words(value)
    if name in CHOICES:
        if method in ("set", "nset"):
            column = CHOICES[name]
            empty = Q(**{f"{column}__isnull": True}) | Q(**{column: 0 if column in INTEGERS else ""})
            return ~empty if method == "set" else empty
        if method not in ("includes", "!includes"):
            raise Unsupported(f"{name} {method}")
        column = CHOICES[name]
        members = _members(value)
        if column in INTEGERS:
            if not all(m.isdigit() for m in members):
                raise Unsupported(name)
            members = [int(m) for m in members]
        q = Q(**{f"{column}__in": members})
        return ~q if method == "!includes" else q
    if name in BITS and method in ("set", "nset"):
        hit = Q(GreaterThan(F("flags").bitand(BITS[name]), 0))
        return hit if method == "set" else ~hit
    if name in COUNTS:
        return _count(COUNTS[name], method or "", value)
    path = name.split("__")
    if path[0] in RELATIONS[Ticket] and len(path) > 1 and name not in CHOICES:
        wanted = NEGATIONS.get(method or "", method or "")
        q = _related(staff, Ticket, path, wanted, value)
        return ~q if wanted != method else q
    if name == "assignee":
        return _assignee(staff, method or "", value)
    if name in FLAGS and method in ("set", "nset"):
        return Q(**{FLAGS[name]: method == "set"})
    if name == "isassigned" and method in ("set", "nset"):
        return ~Q(team_id=0, staff_id=0) if method == "set" else Q(team_id=0, staff_id=0)
    if name in DATES:
        return _date(DATES[name], method or "", value)
    if name in TEXTS:
        return _text(TEXTS[name], method or "", value)
    if field := custom_field(name):
        return _custom(field, method or "", value)
    raise Unsupported(f"{name} {method}")


def criteria_q(staff, criteria: list) -> Q:
    q = Q()
    for item in criteria:
        if not isinstance(item, (list, tuple)) or len(item) != 3 or not isinstance(item[0], str):
            raise Unsupported("unreadable criterion")
        q &= criterion_q(staff, item[0], item[1], item[2])
    return q


def regular_tickets() -> Q:
    """A queue lists a merged ticket's parent, not its children (a linked child still shows)."""
    return Q(ticket_pid=None) | Q(GreaterThan(F("flags").bitand(TICKET_LINKED), 0))


def queue_q(staff, queue: Queue) -> Q:
    everything = {q.pk: q for q in available(staff)}
    return criteria_q(staff, criteria_of(queue, everything)) & regular_tickets()


# ---------------------------------------------------------------------------------------------------------- sorting

SORT_FIELDS = {"created": "created", "lastupdate": "lastupdate", "updated": "updated", "closed": "closed",
               "est_duedate": "est_duedate", "duedate": "duedate", "number": "number"}


def default_ordering(staff, queue: Queue) -> list:
    """The queue's default sort (a queue_sort row, maybe the parent's) as order_by() arguments."""
    everything = {q.pk: q for q in available(staff)}
    current = queue
    while current.flags & FLAG_INHERIT_DEF_SORT and everything.get(current.parent_id or 0):
        current = everything[current.parent_id]
    sort = QueueSort.objects.filter(pk=current.default_sort_id).first() if current.default_sort_id else None
    try:
        names = json.loads(sort.columns) if sort and sort.columns else []
    except ValueError:
        names = []
    out = []
    for name in names:
        descending, field = name.startswith("-"), name.lstrip("-")
        if field == "cdata__priority":  # stored as the priority id in text; descending puts the most urgent first
            urgency = Subquery(TicketPriority.objects.filter(pk=Cast(OuterRef("cdata__priority"), IntegerField()))
                               .values("priority_urgency")[:1])
            out.append(urgency.asc(nulls_last=True) if descending else urgency.desc(nulls_first=True))
        elif field in SORT_FIELDS:
            out.append(("-" if descending else "") + SORT_FIELDS[field])
    return out


def export_columns(staff, queue_id: int) -> list[tuple[str, str]] | None:
    """The export columns (path, heading) of a queue: its own queue_export rows, or its parent's when it inherits
    them. None means the standard export."""
    from .exports import FIELDS  # late: exports imports this module

    everything = {q.pk: q for q in available(staff)}
    current = find(staff, queue_id)
    while current.flags & FLAG_INHERIT_EXPORT and everything.get(current.parent_id or 0):
        current = everything[current.parent_id]
    standard = dict(FIELDS)
    rows = QueueExport.objects.filter(queue_id=current.pk).order_by("sort", "pk")
    return [(r.path, html.unescape(r.heading) if r.heading else standard.get(r.path, r.path)) for r in rows] or None


# ----------------------------------------------------------------------------------------------- counts

def counts(staff, fresh: bool = False) -> dict[str, int | None]:
    key = f"queue-counts.{staff.pk}"
    if not fresh and (hit := cache.get(key)) is not None:
        return hit
    rows = [q for q in available(staff) if q.flags & FLAG_QUEUE or q.staff_id == staff.pk]
    everything = {q.pk: q for q in available(staff)}
    aggregates, result = {}, {}
    for q in rows:
        try:
            criteria = criteria_of(q, everything)
            if any(c[0] == ":keywords" for c in criteria):  # osTicket shows these as "-" too
                raise Unsupported("keywords")
            aggregates[f"q{q.pk}"] = Count("pk", filter=criteria_q(staff, criteria) & regular_tickets(), distinct=True)
        except Unsupported:
            result[str(q.pk)] = None
    if aggregates:
        found = Ticket.objects.filter(visible_tickets(staff)).aggregate(**aggregates)
        result.update({k[1:]: v for k, v in found.items()})
    cache.set(key, result, COUNTS_SECONDS)
    return result


# ------------------------------------------------------------------------------------- the advanced search dialog

def choices(staff) -> dict:
    """What the advanced-search dialog offers (SearchOptions)."""
    from . import actions  # late: actions imports modules that import this one

    topics = [{"id": t.pk, "name": t.topic} for t in HelpTopic.objects.order_by("topic")]
    return {
        "statuses": [{"id": s.pk, "name": content_i18n.status_name(s)} for s in TicketStatus.objects.filter(state__in=("open", "closed")).order_by("sort", "name")],
        "departments": [{"id": d.pk, "name": content_i18n.dept_name(d)} for d in Department.objects.order_by("name") if not d.flags & actions.DEPT_ARCHIVED],
        "topics": topics,
        "priorities": [{"id": p.pk, "name": content_i18n.priority_name(p)} for p in TicketPriority.objects.order_by("priority_urgency")],
        "sources": [{"id": k, "name": n} for k, n in Ticket.SOURCES],
        "agents": [{"id": s.pk, "name": " ".join(filter(None, [s.firstname, s.lastname])) or s.username}
                   for s in Staff.objects.filter(isactive=True, onvacation=False).order_by("firstname", "lastname")],
        "teams": [{"id": t.pk, "name": content_i18n.team_name(t)} for t in Team.objects.annotate(enabled=F("flags").bitand(1)).filter(enabled=1).order_by("name")],
        "periods": [{"id": k, "name": v} for k, v in PERIODS.items()],
    }


def adv_to_criteria(staff, adv) -> list:
    """The dialog's answers as osTicket criteria, keeping only values that exist in the choices (as the PHP does)."""
    if not isinstance(adv, dict):
        return []
    available_choices = choices(staff)
    out: list = []

    def pick(key: str, field: str, options: str) -> None:
        wanted = adv.get(key)
        if not isinstance(wanted, list):
            return
        names = {str(o["id"]): o["name"] for o in available_choices[options]}
        values = {str(v): names[str(v)] for v in wanted if str(v) in names}
        if values:
            out.append([field, "includes", values])

    if isinstance(adv.get("keywords"), str) and adv["keywords"].strip():
        out.append([":keywords", None, adv["keywords"].strip()])
    if adv.get("state") in ("open", "closed"):
        out.append(["status__state", "includes", {adv["state"]: adv["state"].capitalize()}])
    pick("status", "status__id", "statuses")
    pick("dept", "dept_id", "departments")
    pick("topic", "topic_id", "topics")
    pick("priority", "priority", "priorities")
    pick("source", "source", "sources")
    pick("agent", "staff_id", "agents")
    pick("team", "team_id", "teams")
    for key, field in (("overdue", "isoverdue"), ("answered", "isanswered"), ("assigned", "isassigned")):
        if adv.get(key) in ("set", "nset"):
            out.append([field, adv[key], None])
    for key, field in (("created", "created"), ("updated", "lastupdate"), ("closed", "closed"), ("due", "duedate")):
        if adv.get(key) in PERIODS:
            out.append([field, "period", adv[key]])
    return out


def search_q(staff, criteria: list) -> Q:
    try:
        return criteria_q(staff, criteria) & regular_tickets()
    except Unsupported as why:
        raise serializers.ValidationError({"queue": [say('This search uses a criterion that is not supported yet (%s).', why)]}) from None


def queue_filter(staff, queue: Queue) -> Q:
    try:
        return queue_q(staff, queue)
    except Unsupported as why:
        raise serializers.ValidationError({"queue": [say('This queue uses a criterion that is not supported yet (%s).', why)]}) from None


# ---------------------------------------------------------------------------------------------- saved searches

def create_saved_search(staff, name: str, criteria: list) -> Queue:
    title = html.escape(name, quote=True)
    if Queue.objects.filter(title=title, parent_id=0, staff_id=staff.pk).exists():
        raise serializers.ValidationError({"name": ["A saved search with this name exists."]})
    now = timezone.now()
    with transaction.atomic():
        queue = Queue.objects.create(
            parent=None, columns_id=None, default_sort=None, flags=FLAG_INHERIT_COLUMNS, staff=staff, sort=0, title=title,
            config=json.dumps({"criteria": criteria, "conditions": []}), filter=None, root="T", path="", created=now, updated=now)
        queue.path = str(queue.pk)
        queue.save(update_fields=["path"])
    return queue


def delete_saved_search(staff, queue_id: int) -> None:
    queue = _bits(Queue.objects.filter(pk=queue_id, staff_id=staff.pk)).filter(is_queue=0).first()
    if queue is None:
        raise Problem(404, "not-found", "No such saved search")
    with transaction.atomic():
        for model in (QueueColumns, QueueSorts, QueueConfig):
            model.objects.filter(queue_id=queue.pk).delete()
        QueueExport.objects.filter(queue_id=queue.pk).delete()
        queue.delete()

