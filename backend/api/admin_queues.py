"""The editor of the shared ticket queues, their columns and sort orders (scp/app-queue.php). Only criteria the
ticket search can evaluate are offered; others already stored in a queue are kept as they are."""

import json
import re

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.html import escape, strip_tags
from rest_framework import serializers
from rest_framework.response import Response

from osticket.models import (
    Config,
    FormField,
    ListItem,
    Queue,
    QueueColumn,
    QueueColumns,
    QueueConfig,
    QueueExport,
    QueueSort,
    QueueSorts,
    Sla,
    Ticket,
)

from . import exports, fields, queue_views, queues
from .admin_common import AdminView, BulkInput, each, validated
from .admin_manage import choices
from .directory import invalid
from .i18n.current import say, tr
from .problems import Problem
from .visibility import visible_tickets

SORTABLE = 0x1  # QueueColumnGlue::FLAG_SORTABLE
INHERIT_SORTING = 0x20

METHODS = {"set": "has a value", "nset": "does not have a value", "includes": "includes", "!includes": "does not include",
           "assigned": "assigned", "!assigned": "unassigned", "equal": "is", "nequal": "is not", "contains": "contains",
           "match": "matches", "before": "before", "after": "after", "between": "between", "period": "period",
           "past": "in the past", "future": "in the future", "ndaysago": "in the last", "ndays": "in the next",
           "distpast": "more than ... ago", "distfut": "more than ... from now", "greater": "greater than", "less": "less than"}
UNITS = {"m": "months", "w": "weeks", "d": "days", "h": "hours", "i": "minutes"}
CHOICE_METHODS = ("includes", "!includes", "set", "nset")
TEXT_METHODS = ("set", "nset", "equal", "nequal", "contains", "match")
DATE_METHODS = ("set", "nset", "equal", "nequal", "before", "after", "between", "period", "ndaysago", "distpast", "past")
DUE_METHODS = (*DATE_METHODS, "future", "ndays", "distfut")
COUNT_METHODS = ("equal", "greater", "less")

FILTERS = {"": "None", "link:ticket": "Ticket link", "link:ticketP": "Ticket link with preview", "link:user": "User link",
           "link:org": "Organization link", "date:full": "Date and time", "date:human": "Relative date"}
TRUNCATE = {"wrap": "Wrap Lines", "ellipsis": "Add Ellipsis", "clip": "Clip Text", "lclip": "Clip Beginning Text"}
STYLES = {"background-color": None, "color": None,
          "font-family": ("monospace", "serif", "sans-serif", "cursive", "fantasy"),
          "font-size": ("small", "medium", "large", "smaller", "larger"), "font-style": ("normal", "italic", "oblique"),
          "font-weight": ("lighter", "normal", "bold", "bolder"), "text-decoration": ("none", "underline"),
          "text-transform": ("uppercase", "lowercase", "capitalize")}
COLOR = re.compile(r"#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,30}")


def load(text: str | None, default):
    try:
        found = json.loads(text) if text else default
    except ValueError:
        return default
    return found if isinstance(found, type(default)) else default


# ---- what can be searched ------------------------------------------------------------------------------------

def custom_fields() -> dict[str, FormField]:
    found = FormField.objects.filter(form__type="T").exclude(name__in=("subject", "priority"))
    return {f"cdata__{f.name or f'field_{f.pk}'}": f for f in found.order_by("sort", "pk")
            if f.type not in ("files", "thread", "break", "info")}


def field_choices(field: FormField) -> list[dict]:
    if field.type.startswith("list-") and field.type[5:].isdigit():
        return choices((str(i.pk), i.value) for i in ListItem.objects.filter(list_id=int(field.type[5:])).order_by("sort", "value"))
    return [{"id": c["key"], "name": c["name"]} for c in fields._choices(field)]


def searchable(staff) -> dict[str, dict]:
    options = queues.choices(staff)
    out: dict[str, dict] = {}

    def add(path, label, methods, picks=()):
        picks = [{"id": str(c["id"]), "name": c["name"]} for c in picks]
        dated = "period" in methods
        out[path] = {"path": path, "label": label, "choices": picks, "methods": [
            {"id": m, "name": METHODS[m], "widget": "date" if dated and m in ("equal", "nequal") else widget_of(m)}
            for m in methods]}

    agents = [("M", "Me"), *((f"s{a['id']}", a["name"]) for a in options["agents"])]
    teams = [("T", "One of my teams"), *((f"t{t['id']}", t["name"]) for t in options["teams"])]
    add("status__state", "Status State", ("includes", "!includes"), choices([("open", "Open"), ("closed", "Closed")]))
    add("status__id", "Status", CHOICE_METHODS, options["statuses"])
    add("dept_id", "Department", CHOICE_METHODS, options["departments"])
    add("topic_id", "Help Topic", CHOICE_METHODS, options["topics"])
    add("source", "Source", CHOICE_METHODS, options["sources"])
    add("cdata__priority", "Priority", CHOICE_METHODS, options["priorities"])
    add("assignee", "Assignee", ("assigned", "!assigned", "includes", "!includes"), choices([*agents, *teams]))
    add("staff_id", "Assigned Agent", CHOICE_METHODS, options["agents"])
    add("team_id", "Assigned Team", CHOICE_METHODS, options["teams"])
    add("sla_id", "SLA Plan", CHOICE_METHODS, choices(Sla.objects.order_by("name").values_list("pk", "name")))
    add("isoverdue", "Overdue", ("set", "nset"))
    add("isanswered", "Answered", ("set", "nset"))
    add("isassigned", "Assigned", ("set", "nset"))
    add("number", "Ticket Number", TEXT_METHODS)
    add("cdata__subject", "Subject", TEXT_METHODS)
    for path, label in (("created", "Created"), ("lastupdate", "Last Update"), ("closed", "Closed"), ("reopened", "Reopened")):
        add(path, label, DATE_METHODS)
    add("ip_address", "IP Address", TEXT_METHODS)
    for path, label in (("merged", "Merged"), ("linked", "Linked")):
        add(path, label, ("set", "nset"))
    for path, label in (("thread_count", "Thread Count"), ("attachment_count", "Attachment Count"),
                        ("collaborator_count", "Collaborator Count"), ("task_count", "Task Count"),
                        ("reopen_count", "Reopen Count")):
        add(path, label, COUNT_METHODS)
    for path, label in (("user__name", "Requester Name"), ("user__emails__address", "Requester Email"),
                        ("user__org__name", "Organization")):
        add(path, label, TEXT_METHODS)
    add("duedate", "Due Date", DUE_METHODS)
    add("est_duedate", "SLA Due Date", DUE_METHODS)
    for path, field in custom_fields().items():
        label = field.label or field.name
        if field.type == "bool":
            add(path, label, ("set", "nset"))
        elif field.type in ("choices", "priority") or field.type.startswith("list-"):
            add(path, label, CHOICE_METHODS, field_choices(field))
        elif field.type in ("text", "memo", "phone"):
            add(path, label, TEXT_METHODS)
        elif field.type == "datetime":
            add(path, label, DATE_METHODS)
    return out


def widget_of(method: str) -> str:
    if method in ("includes", "!includes"):
        return "multi"
    if method in ("equal", "nequal", "contains", "match", "greater", "less"):
        return "text"
    if method in ("before", "after"):
        return "date"
    if method == "between":
        return "between"
    if method == "period":
        return "period"
    if method in ("ndaysago", "ndays", "distpast", "distfut"):
        return "span"
    return "none"


def widget_for(method: str, entry: dict) -> str:
    return next(m["widget"] for m in entry["methods"] if m["id"] == method)


def shown_value(widget: str, value):
    if widget == "multi":
        return [str(k) for k in value] if isinstance(value, dict) else []
    if widget in ("between", "span"):
        return value if isinstance(value, dict) else {}
    return None if widget == "none" else "" if value is None else str(value)


def stored_value(widget: str, entry: dict, value):
    """The editor's value the way the queue stores it; None when something is missing or wrong."""
    def day(text) -> str | None:
        return text if isinstance(text, str) and re.fullmatch(r"\d{4}-\d\d-\d\d([ T]\d\d:\d\d(:\d\d)?)?", text) else None

    if widget == "multi":
        names = {c["id"]: c["name"] for c in entry["choices"]}
        picked = {str(v): names[str(v)] for v in value if str(v) in names} if isinstance(value, list) else {}
        return picked or None
    if widget == "date":
        return day(value)
    if widget == "between":
        sides = value if isinstance(value, dict) else {}
        left, right = day(sides.get("left")), day(sides.get("right"))
        return {"left": left, "right": right} if left and right else None
    if widget == "span":
        span = value if isinstance(value, dict) else {}
        until, unit = str(span.get("until", "")), span.get("int") or "d"
        return {"until": until, "int": unit} if until.isascii() and until.isdigit() and len(until) <= 6 and unit in UNITS else None
    if widget == "period":
        return value if value in queues.PERIODS else None
    text = str(value).strip() if isinstance(value, str) else ""
    return text if text and len(text) <= 255 else None


def rows_in(sent: list, known: dict, kept: list, key: str) -> list:
    """[field, method, value] triples from the editor's rows; `kept`: the triples already stored."""
    out = []
    for index, row in enumerate(sent):
        where = f"{key}.{index}"
        path, method = row.get("path", ""), row.get("method", "")
        entry = known.get(path)
        if entry is None or method not in [m["id"] for m in entry["methods"]]:
            same = [path, method, row.get("value")]
            if same not in kept:
                raise invalid(where, "Select a field and a search method")
            out.append(same)
            continue
        widget = widget_for(method, entry)
        value = None if widget == "none" else stored_value(widget, entry, row.get("value"))
        if widget != "none" and value is None:
            raise invalid(where, say('%s: a value is required', tr(entry['label'])))
        if method == "match":
            try:
                queues._pattern(value)
            except queues.Unsupported:
                raise invalid(where, say('%s: not a regular expression', tr(entry['label']))) from None
        out.append([path, method, value])
    return out


def rows_out(triples: list, known: dict) -> list[dict]:
    out = []
    for path, method, value in triples:
        entry = known.get(path)
        if entry is None or method not in [m["id"] for m in entry["methods"]]:
            out.append({"path": path, "method": method, "value": value, "supported": False})
        else:
            out.append({"path": path, "method": method, "value": shown_value(widget_for(method, entry), value),
                        "supported": True})
    return out


def styles_in(sent, index: int) -> dict:
    out = {}
    for name, value in (sent or {}).items():
        if name not in STYLES or not isinstance(value, str):
            raise invalid(f"conditions.{index}", "Unknown style")
        allowed = STYLES[name]
        if value and not (value in allowed if allowed else COLOR.fullmatch(value)):
            raise invalid(f"conditions.{index}", say('Not a valid %s', name))
        if value:
            out[name] = value
    return out


# ---- the parts of a queue ------------------------------------------------------------------------------------

def shared() -> dict[int, Queue]:
    return {q.pk: q for q in Queue.objects.filter(staff_id=0, root="T")}


def find(queue_id: int) -> Queue:
    queue = Queue.objects.filter(pk=queue_id, staff_id=0, root="T").first()
    if queue is None:
        raise Problem(404, "not-found", "Unknown or invalid queue")
    return queue


def full_name(queue: Queue, everything: dict[int, Queue]) -> str:
    parent = everything.get(queue.parent_id or 0)
    title = queues.display_title(queue)
    return f"{full_name(parent, everything)} / {title}" if parent and parent.pk != queue.pk else title


def lineage(queue_id: int, everything: dict[int, Queue]) -> list[int]:
    out: list[int] = []
    while queue_id in everything and queue_id not in out:
        out.append(queue_id)
        queue_id = everything[queue_id].parent_id or 0
    return out


def data_sources() -> dict[str, str]:
    found = dict(exports.FIELDS) | {"assignee": "Assignee"}
    return found | {path: field.label or field.name for path, field in custom_fields().items()}


def stored(queue: Queue | None) -> dict:
    config = queue.config if queue else None
    data = load(config, {}) or {"criteria": load(config, [])}  # the built-in queues store the bare list
    return {"criteria": [c for c in data.get("criteria", []) if isinstance(c, list) and len(c) == 3],
            "conditions": [c for c in data.get("conditions", []) if isinstance(c, dict)
                           and isinstance(c.get("crit"), list) and len(c["crit"]) == 3]}


def column_rows(queue: Queue) -> list[dict]:
    links = QueueColumns.objects.filter(queue_id=queue.pk, staff_id=0).order_by("sort")
    names = dict(QueueColumn.objects.values_list("pk", "name"))
    return [{"id": link.column_id, "name": names.get(link.column_id, ""), "heading": link.heading or "",
             "width": link.width, "sortable": bool(link.bits & SORTABLE)} for link in links]


def editor(staff, queue: Queue, parent: Queue | None, *, new: bool, source: Queue | None = None) -> dict:
    """`queue` is the row being edited; `source` is the queue whose parts fill the form (a copy or itself)."""
    known, everything = searchable(staff), shared()
    source = source or (None if new else queue)
    data = stored(source)
    flags = queue.flags
    keywords = next((c[2] for c in data["criteria"] if c[0] == ":keywords"), "")
    mine = set() if new else {pk for pk in everything if queue.pk in lineage(pk, everything)}
    exported = QueueExport.objects.filter(queue_id=source.pk).order_by("sort", "pk") if source else []
    return {
        "values": {
            "id": None if new else queue.pk, "name": "" if new else queues.display_title(queue),
            "parent_id": parent.pk if parent else 0, "filter": queue.filter or "",
            "sort_id": "::" if flags & queues.FLAG_INHERIT_DEF_SORT else str(queue.default_sort_id or ""),
            "criteria": rows_out([c for c in data["criteria"] if c[0] != ":keywords"], known), "keywords": keywords,
            "conditions": [rows_out([c["crit"]], known)[0] | {"styles": c.get("prop") or {}} for c in data["conditions"]],
            "inherit_columns": bool(flags & queues.FLAG_INHERIT_COLUMNS), "columns": column_rows(source) if source else [],
            "inherit_sorting": bool(flags & INHERIT_SORTING),
            "sorts": list(QueueSorts.objects.filter(queue_id=source.pk).order_by("sort").values_list("queue_sort_id", flat=True)) if source else [],
            "inherit_exports": bool(flags & queues.FLAG_INHERIT_EXPORT),
            "exports": [{"path": r.path, "heading": r.heading or ""} for r in exported],
        },
        "options": {
            "parents": [{"id": pk, "name": full_name(q, everything)} for pk, q in everything.items() if pk not in mine],
            "fields": list(known.values()), "periods": choices(queues.PERIODS.items()), "units": choices(UNITS.items()),
            "styles": {name: list(allowed) if allowed else "color" for name, allowed in STYLES.items()},
            "columns": [{"id": c.pk, "name": c.name} for c in QueueColumn.objects.order_by("name", "pk")],
            "sorts": [{"id": s.pk, "name": s.name} for s in QueueSort.objects.order_by("name", "pk")],
            "export_fields": choices(data_sources().items()),
        },
    }


class RowInput(serializers.Serializer):
    path = serializers.CharField(max_length=64)
    method = serializers.CharField(max_length=16, required=False, allow_null=True, default="")
    value = serializers.JSONField(required=False, allow_null=True, default=None)
    styles = serializers.DictField(required=False)


class ColumnLink(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    heading = serializers.CharField(max_length=64, allow_blank=True, default="")
    width = serializers.IntegerField(min_value=0, max_value=10_000, default=100)
    sortable = serializers.BooleanField(default=True)


class ExportField(serializers.Serializer):
    path = serializers.CharField(max_length=64)
    heading = serializers.CharField(max_length=64, allow_blank=True, default="")


class QueueInput(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True, max_length=60)
    parent_id = serializers.IntegerField(required=False, min_value=0)
    filter = serializers.CharField(required=False, allow_blank=True, max_length=64)
    sort_id = serializers.CharField(required=False, allow_blank=True, max_length=10)
    criteria = serializers.ListField(required=False, child=RowInput(), max_length=50)
    keywords = serializers.CharField(required=False, allow_blank=True, max_length=200)
    conditions = serializers.ListField(required=False, child=RowInput(), max_length=50)
    inherit_columns = serializers.BooleanField(required=False)
    columns = serializers.ListField(required=False, child=ColumnLink(), max_length=30)
    inherit_sorting = serializers.BooleanField(required=False)
    sorts = serializers.ListField(required=False, child=serializers.IntegerField(min_value=1), max_length=50)
    inherit_exports = serializers.BooleanField(required=False)
    exports = serializers.ListField(required=False, child=ExportField(), max_length=60)


def apply(staff, queue: Queue, data: dict) -> list:
    """Put what was sent on the queue row (not saved) and give back its own criteria."""
    everything, known = shared(), searchable(staff)
    old = stored(queue if queue.pk else None)
    name = strip_tags(data.get("name", queues.display_title(queue))).strip()
    if not name:
        raise invalid("name", "A title is required")
    title = escape(name)
    if len(title) > 60:
        raise invalid("name", "Name is too long")
    parent_id = data.get("parent_id", queue.parent_id or 0)
    if parent_id and parent_id not in everything:
        raise invalid("parent_id", "Select a valid queue")
    if parent_id and queue.pk and queue.pk in lineage(parent_id, everything):
        raise invalid("parent_id", "Cannot be a descendent of itself")
    if Queue.objects.filter(title=title, parent_id=parent_id or 0, staff_id=0).exclude(pk=queue.pk).exists():
        raise invalid("name", "Saved queue with same name exists")
    queue.title, queue.parent_id = title, parent_id or None

    flags = queue.flags | queues.FLAG_INHERIT_CRITERIA if parent_id else queue.flags & ~queues.FLAG_INHERIT_CRITERIA
    for key, bit in (("inherit_columns", queues.FLAG_INHERIT_COLUMNS), ("inherit_sorting", INHERIT_SORTING),
                     ("inherit_exports", queues.FLAG_INHERIT_EXPORT)):
        on = bool(parent_id) and data.get(key, bool(queue.flags & bit))
        flags = flags | bit if on else flags & ~bit

    quick = data.get("filter", queue.filter or "")
    if quick == "::" and not parent_id:
        raise invalid("filter", "No parent selected")
    if quick not in ("", "::") and quick not in known:
        raise invalid("filter", "Select an item from the list")
    queue.filter = quick or None

    sort_id = data.get("sort_id", "::" if queue.flags & queues.FLAG_INHERIT_DEF_SORT else str(queue.default_sort_id or ""))
    flags &= ~queues.FLAG_INHERIT_DEF_SORT
    if sort_id == "::":
        if not parent_id:
            raise invalid("sort_id", "No parent selected")
        flags, queue.default_sort_id = flags | queues.FLAG_INHERIT_DEF_SORT, None
    elif sort_id not in ("", "0"):
        if not (sort_id.isdigit() and QueueSort.objects.filter(pk=int(sort_id)).exists()):
            raise invalid("sort_id", "Select an item from the list")
        queue.default_sort_id = int(sort_id)
    else:
        queue.default_sort_id = None
    queue.flags = flags

    kept_keywords = next((c[2] for c in old["criteria"] if c[0] == ":keywords"), "")
    criteria = [c for c in old["criteria"] if c[0] != ":keywords"]
    if "criteria" in data:
        criteria = rows_in(data["criteria"], known, criteria, "criteria")
    keywords = data.get("keywords", kept_keywords).strip()
    if keywords:
        if len(re.findall(r'"[^"]+"|[^\s"]+', keywords)) > 3:
            raise invalid("keywords", "Search term cannot have more than 3 keywords")
        criteria.append([":keywords", None, keywords])
    if not criteria:
        raise invalid("criteria", "No fields selected for searching")
    conditions = old["conditions"]
    if "conditions" in data:
        kept = [c["crit"] for c in conditions]
        triples = rows_in(data["conditions"], known, kept, "conditions")
        conditions = [{"crit": crit, "prop": styles_in(row.get("styles"), i)}
                      for i, (crit, row) in enumerate(zip(triples, data["conditions"], strict=True))]
    queue.config = json.dumps({"criteria": criteria, "conditions": conditions}, ensure_ascii=False)
    return criteria


def save_parts(queue: Queue, data: dict) -> None:
    flags = queue.flags
    if "columns" in data and not flags & queues.FLAG_INHERIT_COLUMNS:
        wanted = {c["id"]: c for c in data["columns"]}
        if QueueColumn.objects.filter(pk__in=wanted).count() != len(wanted):
            raise invalid("columns", "Unknown column")
        QueueColumns.objects.filter(queue_id=queue.pk, staff_id=0).delete()
        for position, column in enumerate(wanted.values()):
            QueueColumns.objects.create(queue_id=queue.pk, column_id=column["id"], staff_id=None, sort=position,
                                        heading=strip_tags(column["heading"]), width=column["width"],
                                        bits=SORTABLE if column["sortable"] else 0)
    if "sorts" in data and not flags & INHERIT_SORTING:
        order = list(dict.fromkeys(data["sorts"]))
        if QueueSort.objects.filter(pk__in=order).count() != len(order):
            raise invalid("sorts", "Unknown sort")
        QueueSorts.objects.filter(queue_id=queue.pk).delete()
        for position, sort_id in enumerate(order):
            QueueSorts.objects.create(queue_id=queue.pk, queue_sort_id=sort_id, sort=position, bits=0)
    if "exports" in data and not flags & queues.FLAG_INHERIT_EXPORT:
        sources = data_sources()
        if any(e["path"] not in sources for e in data["exports"]):
            raise invalid("exports", "Unknown export field")
        QueueExport.objects.filter(queue_id=queue.pk).delete()
        for position, item in enumerate({e["path"]: e for e in data["exports"]}.values(), 1):
            QueueExport.objects.create(queue_id=queue.pk, path=item["path"], heading=strip_tags(item["heading"]) or None,
                                       sort=position)
    # a sub-queue with nothing of its own shows what its parent does
    if queue.parent_id:
        for model, bit in ((QueueColumns, queues.FLAG_INHERIT_COLUMNS), (QueueSorts, INHERIT_SORTING),
                           (QueueExport, queues.FLAG_INHERIT_EXPORT)):
            if not model.objects.filter(queue_id=queue.pk).exists():
                queue.flags |= bit


def repath(queue: Queue) -> None:
    """`path` is /<grandparent>/<parent>/<id>/ for the queue and every queue below it."""
    everything = shared()
    everything[queue.pk] = queue
    for row in everything.values():
        chain = lineage(row.pk, everything)
        if queue.pk in chain:
            row.path = "/" + "/".join(str(pk) for pk in reversed(chain)) + "/"
            Queue.objects.filter(pk=row.pk).update(path=row.path)


def blank(parent: Queue | None = None) -> Queue:
    now = timezone.now()
    flags = queues.FLAG_QUEUE
    if parent:
        flags |= queues.FLAG_INHERIT_CRITERIA | queues.FLAG_INHERIT_COLUMNS | queues.FLAG_INHERIT_DEF_SORT | queues.FLAG_INHERIT_EXPORT
    return Queue(parent_id=parent.pk if parent else None, columns_id=None, default_sort_id=None, flags=flags, staff_id=None,
                 sort=0, title="", config="", filter=None, root="T", path="/", created=now, updated=now)


@transaction.atomic
def save(staff, queue: Queue, data: dict) -> dict:
    new = queue.pk is None
    apply(staff, queue, data)
    queue.updated = timezone.now()
    queue.save()
    save_parts(queue, data)
    queue.save(update_fields=["flags"])
    repath(queue)
    out = editor(staff, queue, shared().get(queue.parent_id or 0), new=False)
    return out | {"message": say("Successfully added %s" if new else "Successfully updated %s", queues.display_title(queue))}


class QueuesRoot(queue_views.Queues):
    def post(self, request):
        if not request.user.staff.isadmin:
            raise Problem(403, "forbidden", "Access Denied")
        data = validated(QueueInput, request)
        out = save(request.user.staff, blank(shared().get(data.get("parent_id", 0))), data)
        response = Response(out, status=201)
        response["Location"] = f"/api/v1/queues/{out['values']['id']}"
        return response


class QueueForm(AdminView):
    """GET /queues/form?parent=&clone=: the editor of a queue not yet saved."""

    def get(self, request):
        everything = shared()

        def asked(name):
            value = request.query_params.get(name, "")
            return everything.get(int(value)) if value.isdigit() else None

        source, parent = asked("clone"), asked("parent")
        if source:
            parent = everything.get(source.parent_id or 0)
        queue = blank(parent)
        if source:
            queue.flags, queue.filter, queue.default_sort_id = source.flags, source.filter, source.default_sort_id
        out = editor(request.user.staff, queue, parent, new=True, source=source)
        if not out["values"]["criteria"]:
            out["values"]["criteria"] = [{"path": "status__state", "method": "includes", "value": ["open"], "supported": True}]
        return Response(out)


class QueueItem(AdminView):
    def get(self, request, queue_id: int):
        queue = find(queue_id)
        return Response(editor(request.user.staff, queue, shared().get(queue.parent_id or 0), new=False))

    def patch(self, request, queue_id: int):
        return Response(save(request.user.staff, find(queue_id), validated(QueueInput, request)))


class PreviewInput(QueueInput):
    id = serializers.IntegerField(required=False, min_value=1)


class QueuePreview(AdminView):
    def post(self, request):
        staff, data = request.user.staff, validated(PreviewInput, request)
        everything = shared()
        queue = find(data["id"]) if "id" in data else blank(everything.get(data.get("parent_id", 0)))
        data = data | {"name": f"preview {timezone.now().timestamp()}"}  # the title is not part of a preview
        own = apply(staff, queue, data)
        parent = everything.get(queue.parent_id or 0)
        try:
            criteria = (queues.criteria_of(parent, everything) if parent else []) + own
            found = Ticket.objects.filter(visible_tickets(staff)).filter(queues.criteria_q(staff, criteria)
                                                                         & queues.regular_tickets()).distinct()
            total = found.count()
        except queues.Unsupported as why:
            raise invalid("criteria", say('This search uses a criterion that is not supported yet (%s)', why)) from None
        shown = column_rows(queue) if queue.pk else []
        if "columns" in data:
            shown = [dict(c) for c in data["columns"]]
        if not shown and parent:
            shown = column_rows(parent)
        paths = dict(QueueColumn.objects.values_list("pk", "primary"))
        columns = [(paths.get(c["id"], ""), c["heading"]) for c in shown] or [("number", "Ticket"), ("cdata__subject", "Subject")]
        tickets = list(found.select_related("cdata", "user", "dept", "topic", "status", "staff", "team")
                       .order_by(*queues.default_ordering(staff, queue), F("pk").desc())[:10])
        rows = list(exports.csv_rows(tickets, staff, [path for path, _ in columns]))
        return Response({"head": [heading for _, heading in columns], "rows": rows, "total": total})


class QueueBulkInput(BulkInput):
    action = serializers.ChoiceField(choices=["enable", "disable", "delete"])


class QueueBulk(AdminView):
    def post(self, request):
        data = validated(QueueBulkInput, request)
        default = Config.objects.filter(namespace="core", key="default_ticket_queue").values_list("value", flat=True).first()

        @transaction.atomic
        def run(pk):
            queue = find(pk)
            if data["action"] != "delete":
                off = data["action"] == "disable"
                queue.flags = queue.flags | queues.FLAG_DISABLED if off else queue.flags & ~queues.FLAG_DISABLED
                queue.save(update_fields=["flags"])
                return
            if str(pk) == default:
                raise Problem(409, "locked", "The default queue cannot be deleted")
            if Queue.objects.filter(parent_id=pk).exists():
                raise Problem(409, "locked", "Delete or move its sub-queues first")
            for model in (QueueColumns, QueueSorts, QueueConfig, QueueExport):
                model.objects.filter(queue_id=pk).delete()
            queue.delete()

        return Response(each(data["ids"], run))


# ---- column and sort definitions -----------------------------------------------------------------------------

class ColumnInput(serializers.Serializer):
    name = serializers.CharField(max_length=64)
    primary = serializers.CharField(max_length=64)
    secondary = serializers.CharField(max_length=64, required=False, allow_blank=True, allow_null=True)
    filter = serializers.CharField(max_length=32, required=False, allow_blank=True, allow_null=True)
    truncate = serializers.ChoiceField(choices=list(TRUNCATE), required=False, default="wrap")


class ColumnDefinition(AdminView):
    """Column definitions are shared by every queue; column 0 is a new one."""

    def payload(self, column: QueueColumn | None) -> dict:
        return {"values": {"id": column.pk if column else None, "name": column.name if column else "",
                           "primary": column.primary if column else "", "secondary": (column.secondary or "") if column else "",
                           "filter": (column.filter or "") if column else "",
                           "truncate": (column.truncate or "wrap") if column else "wrap"},
                "options": {"sources": choices(data_sources().items()), "filter": choices(FILTERS.items()),
                            "truncate": choices(TRUNCATE.items())}}

    def column(self, queue_id: int, column_id: int) -> QueueColumn | None:
        find(queue_id)
        if not column_id:
            return None
        column = QueueColumn.objects.filter(pk=column_id).first()
        if column is None:
            raise Problem(404, "not-found", "Unknown or invalid column")
        return column

    def get(self, request, queue_id: int, column_id: int):
        return Response(self.payload(self.column(queue_id, column_id)))

    def put(self, request, queue_id: int, column_id: int):
        column = self.column(queue_id, column_id) or QueueColumn(flags=0, annotations="[]", conditions="[]")
        data = validated(ColumnInput, request)
        sources = data_sources() | {column.primary: "", column.secondary: ""}
        for key in ("primary", "secondary"):
            if data.get(key) and data[key] not in sources:
                raise invalid(key, "Select a value from the list")
        if (data.get("filter") or "") not in FILTERS:
            raise invalid("filter", "Select a value from the list")
        name = strip_tags(data["name"]).strip()
        if not name:
            raise invalid("name", "A name is required")
        column.name, column.primary, column.truncate = name, data["primary"], data["truncate"]
        column.secondary, column.filter = data.get("secondary") or None, data.get("filter") or None
        column.save()
        return Response(self.payload(column))


class SortRow(serializers.Serializer):
    path = serializers.CharField(max_length=64)
    desc = serializers.BooleanField(default=False)


class SortInput(serializers.Serializer):
    name = serializers.CharField(max_length=64)
    rows = serializers.ListField(child=SortRow(), min_length=1, max_length=10)


class SortDefinition(AdminView):
    """Sort orders are shared by every queue; sort 0 is a new one."""

    def payload(self, staff, sort: QueueSort | None) -> dict:
        names = load(sort.columns if sort else None, [])
        return {"values": {"id": sort.pk if sort else None, "name": sort.name if sort else "",
                           "rows": [{"path": n.lstrip("-"), "desc": n.startswith("-")} for n in names]},
                "options": {"fields": [{"id": path, "name": e["label"]} for path, e in searchable(staff).items()]}}

    def sort(self, queue_id: int, sort_id: int) -> QueueSort | None:
        find(queue_id)
        if not sort_id:
            return None
        sort = QueueSort.objects.filter(pk=sort_id).first()
        if sort is None:
            raise Problem(404, "not-found", "Unknown or invalid sort")
        return sort

    def get(self, request, queue_id: int, sort_id: int):
        return Response(self.payload(request.user.staff, self.sort(queue_id, sort_id)))

    def put(self, request, queue_id: int, sort_id: int):
        sort = self.sort(queue_id, sort_id) or QueueSort(root="T")
        data = validated(SortInput, request)
        known = set(searchable(request.user.staff)) | {n.lstrip("-") for n in load(sort.columns, [])}
        if any(row["path"] not in known for row in data["rows"]):
            raise invalid("rows", "Unknown field")
        name = strip_tags(data["name"]).strip()
        if not name:
            raise invalid("name", "A title is required")
        sort.name, sort.updated = name, timezone.now()
        sort.columns = json.dumps([("-" if row["desc"] else "") + row["path"] for row in data["rows"]])
        sort.save()
        return Response(self.payload(request.user.staff, sort))
