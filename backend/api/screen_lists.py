"""The queue table of the agent panel: the queue's own columns and sorts, and one page of rows."""

from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import (
    Config,
    Lock,
    Queue,
    QueueColumn,
    QueueColumns,
    QueueSort,
    QueueSorts,
    TicketStatus,
)

from . import content_i18n, exports, queues
from . import permissions as perm
from .profile import agent_config, system_page_size
from .views import list_queryset

INHERIT_SORTING = 0x20
DATE_PATHS = ("created", "lastupdate", "est_duedate", "duedate", "closed")


def _source(queue: Queue, everything: dict, bit: int) -> Queue:
    """The queue whose columns or sorts apply: the parent's while it inherits them."""
    while queue.flags & bit and everything.get(queue.parent_id or 0):
        queue = everything[queue.parent_id]
    return queue


def _default_queue(staff) -> int:
    if own := int(agent_config(staff).get("default_ticket_queue_id") or 0):
        return own
    value = Config.objects.filter(namespace="core", key="default_ticket_queue").values_list("value", flat=True).first()
    return int(value) if value and value.isdigit() else Queue.objects.order_by("sort", "pk").first().pk


def columns_of(queue: Queue, staff, everything: dict) -> list[tuple[str, str, int]]:
    """[(path, heading, column id)]"""
    source = queue
    if queue.columns_id and everything.get(queue.columns_id):
        source = everything[queue.columns_id]
    source = _source(source, everything, queues.FLAG_INHERIT_COLUMNS)
    links = list(QueueColumns.objects.filter(queue_id=source.pk, staff_id=staff.pk).order_by("sort")) or list(
        QueueColumns.objects.filter(queue_id=source.pk, staff_id=0).order_by("sort"))
    found = {c.pk: c for c in QueueColumn.objects.filter(pk__in=[link.column_id for link in links])}
    return [(found[link.column_id].primary, link.heading or found[link.column_id].name, link.column_id)
            for link in links if link.column_id in found]


def _sorted(qs, sort: QueueSort, reverse: bool):
    import json

    try:
        names = json.loads(sort.columns or "[]")
    except ValueError:
        return qs
    order = []
    for name in names:
        descending, field = name.startswith("-") != reverse, name.lstrip("-")
        field = {"cdata__priority": "cdata__priority", "lastupdate": "lastupdate"}.get(field, queues.SORT_FIELDS.get(field))
        if field:
            order.append(("-" if descending else "") + field)
    return qs.order_by(*order, "-ticket_id") if order else qs


class TicketTable(APIView):
    def get(self, request):
        staff = request.user.staff
        params = request.query_params.dict()
        everything = {q.pk: q for q in queues.available(staff)}
        text = params.pop("q", "").strip()[:200]
        advanced = params.get("adv", "")
        if text:
            import json

            params["adv"] = json.dumps({"keywords": text})
        searching = bool(params.get("adv"))
        queue = None
        if not searching:
            params["queue"] = params.get("queue") or str(_default_queue(staff))
            queue = queues.find(staff, int(params["queue"])) if params["queue"].isdigit() else None
            if queue is None:
                raise serializers.ValidationError({"queue": ["Use a queue id."]})
        sort_id = params.pop("sort", "").removeprefix("qs-")
        reverse = params.pop("dir", "") == "1"
        qs = list_queryset(staff, params).distinct()
        base = queue or everything.get(_default_queue(staff)) or next(iter(everything.values()), None)
        sorts = []
        if base is not None:
            links = QueueSorts.objects.filter(queue_id=_source(base, everything, INHERIT_SORTING).pk).order_by("sort")
            named = {s.pk: s for s in QueueSort.objects.filter(pk__in=[link.queue_sort_id for link in links])}
            sorts = [{"id": f"qs-{i.queue_sort_id}", "name": named[i.queue_sort_id].name} for i in links if i.queue_sort_id in named]
        if sort_id.isdigit() and (chosen := QueueSort.objects.filter(pk=int(sort_id)).first()):
            qs = _sorted(qs, chosen, reverse)
        size = staff.max_page_size or system_page_size()
        total = qs.count()
        page = max(1, min(int(params["page"]) if params.get("page", "").isdigit() else 1, max(1, -(-total // size))))
        tickets = list(qs[(page - 1) * size:page * size])
        columns = columns_of(base, staff, everything) if base is not None else []
        paths = [path for path, _, _ in columns]
        extra = exports.counts(tickets)
        cells = list(exports.csv_rows(tickets, staff, paths)) if paths else [[] for _ in tickets]
        locked = set(Lock.objects.filter(pk__in=[t.lock_id for t in tickets if t.lock_id], expire__gt=timezone.now())
                     .values_list("pk", flat=True))
        rows = []
        for ticket, values in zip(tickets, cells, strict=True):
            for i, path in enumerate(paths):  # dates go as they are; the screen writes them in the agent's way
                if path in DATE_PATHS:
                    value = getattr(ticket, path, None)
                    values[i] = value.isoformat() if value else ""
            cdata = getattr(ticket, "cdata", None)
            rows.append({"id": ticket.pk, "number": ticket.number or "", "subject": (cdata.subject if cdata else "") or "",
                         "source": (ticket.source or "").lower(), "overdue": bool(ticket.isoverdue),
                         "threads": extra["threads"].get(ticket.pk, 0), "attachments": extra["attachments"].get(ticket.pk, 0),
                         "locked": ticket.lock_id in locked, "cells": [str(v) for v in values]})
        name = f"Search: {text}" if text else "Advanced Search" if advanced else queue.title
        return Response({
            "queue": {"id": 0 if searching else queue.pk, "name": name},
            "total": total, "page": page, "pageSize": size,
            "columns": [{"id": pk, "heading": heading, "kind": "".join(c if c.isalnum() else "-" for c in path.lower())}
                        for path, heading, pk in columns],
            "rows": rows, "sorts": sorts,
            "canManage": any(perm.CLOSE in p for p in _permissions(staff)),
        })


class TicketListOptions(APIView):
    """What a change of several tickets offers; each ticket is still checked when it is applied."""

    def get(self, request):
        staff = request.user.staff
        found = queues.choices(staff)
        may_assign = any(perm.ASSIGN in p for p in _permissions(staff))
        return Response({
            "statuses": [{"id": s.pk, "name": content_i18n.status_name(s), "state": s.state}
                         for s in TicketStatus.objects.filter(state__in=("open", "closed")).order_by("sort", "name")],
            "agents": found["agents"] if may_assign else [],
            "teams": found["teams"] if may_assign else [],
        })


def _permissions(staff):
    from .create import all_role_perms

    return all_role_perms(staff)


