"""The audit log (`ost_audit`): the viewer and CSV export of the PHP "Help Desk Audit" plugin, and the names it records."""

import csv
import json
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.http import StreamingHttpResponse
from rest_framework.response import Response

from osticket.models import (
    CannedResponse,
    Content,
    Department,
    Email,
    Event,
    Faq,
    FaqCategory,
    Filter,
    Form,
    FormField,
    HelpTopic,
    List,
    Organization,
    Role,
    Sla,
    Staff,
    Task,
    Team,
    Ticket,
    User,
)

from .admin_common import AdminView
from .exports import delimiter, safe_cell, stamp
from .i18n import N_
from .problems import Problem
from .profile import system_page_size
from .translations import translator

# letter: (label, model, name column, the screen of one object)
TYPES = {
    "S": (N_("Agent"), Staff, None, "#/admin/agents/{}"),
    "B": (N_("Canned Response"), CannedResponse, "title", ""),
    "C": (N_("Category"), FaqCategory, "name", ""),
    "X": (N_("Configuration"), None, None, ""),
    "D": (N_("Department"), Department, "name", "#/admin/departments/{}"),
    "M": (N_("Email"), Email, "name", "#/admin/manage/email/{}"),
    "I": (N_("Email Template"), None, None, ""),
    "Q": (N_("FAQ"), Faq, "question", "#/kb/faq/{}"),
    "N": (N_("Form"), Form, "title", "#/admin/manage/form/{}"),
    "H": (N_("Help Topic"), HelpTopic, "topic", "#/admin/manage/topic/{}"),
    "L": (N_("List"), List, "name", "#/admin/manage/list/{}"),
    "O": (N_("Organization"), Organization, "name", "#/orgs/org/{}"),
    "G": (N_("Page"), Content, "name", "#/admin/manage/page/{}"),
    "R": (N_("Role"), Role, "name", "#/admin/roles/{}"),
    "V": (N_("SLA"), Sla, "name", "#/admin/manage/sla/{}"),
    "A": (N_("Task"), Task, "number", "#/tasks/open/task/{}"),
    "E": (N_("Team"), Team, "name", "#/admin/teams/{}"),
    "T": (N_("Ticket"), Ticket, "number", "#/ticket/{}"),
    "F": (N_("Ticket Filter"), Filter, "name", "#/admin/manage/filter/{}"),
    "U": (N_("User"), User, "name", "#/users/user/{}"),
    "J": (N_("User Account"), None, None, ""),
}
# who, what kind of thing, which one
SENTENCES = {
    "created": N_("%s created %s %s"),
    "edited": N_("%s edited %s %s"),
    "deleted": N_("%s deleted %s %s"),
    "viewed": N_("%s viewed %s %s"),
    "message": N_("%s posted a reply or message on %s %s"),
    "note": N_("%s posted an internal note on %s %s"),
    "collab": N_("%s changed the collaborators of %s %s"),
    "assigned": N_("%s assigned %s %s"),
    "released": N_("%s released %s %s"),
    "transferred": N_("%s transferred %s %s"),
    "referred": N_("%s referred %s %s"),
    "closed": N_("%s closed %s %s"),
    "reopened": N_("%s reopened %s %s"),
    "overdue": N_("%s marked overdue %s %s"),
    "merged": N_("%s merged %s %s"),
    "linked": N_("%s linked %s %s"),
    "unlinked": N_("%s unlinked %s %s"),
    "resent": N_("%s resent a message of %s %s"),
}
SIGNING = {"login": N_("%s signed in"), "logout": N_("%s signed out")}
COLUMNS = "object_type, object_id, event_id, staff_id, user_id, data, ip, timestamp, id"
# the definition of the PHP plugin, which made the table when it was installed
SCHEMA = """CREATE TABLE IF NOT EXISTS {name} (
  `id` int(10) unsigned NOT NULL AUTO_INCREMENT,
  `object_type` char(1) NOT NULL DEFAULT '',
  `object_id` int(10) unsigned NOT NULL,
  `event_id` int(11) unsigned DEFAULT NULL,
  `staff_id` int(10) unsigned NOT NULL DEFAULT '0',
  `user_id` int(10) unsigned NOT NULL DEFAULT '0',
  `data` text,
  `ip` varchar(64) DEFAULT NULL,
  `timestamp` datetime NOT NULL,
  PRIMARY KEY (`id`),
  KEY `staff_id` (`staff_id`),
  KEY `object_type` (`object_type`,`object_id`)
) CHARSET=utf8"""


def table() -> str:
    return connection.ops.quote_name(f"{settings.OST_TABLE_PREFIX}audit")


def available() -> bool:
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"SELECT 1 FROM {table()} LIMIT 1")  # noqa: S608  # nosec B608
        return True
    except DatabaseError:
        return False


def create_table() -> bool:
    if available():
        return False
    with connection.cursor() as cursor:
        cursor.execute(SCHEMA.format(name=table()))
    return True


def names(letter: str, ids) -> dict[int, str]:
    _, model, column, _ = TYPES.get(letter, (None, None, None, ""))
    ids = {i for i in ids if i}
    if model is None or not ids:
        return {}
    if model is Staff:
        return {s.pk: f"{s.firstname or ''} {s.lastname or ''}".strip() or s.username
                for s in Staff.objects.filter(pk__in=ids)}
    return {pk: str(value or "") for pk, value in model.objects.filter(pk__in=ids).values_list("pk", column)}


def _data(text) -> dict:
    try:
        value = json.loads(text or "")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _text(value) -> str:
    if isinstance(value, dict):
        value = value.get("name", "")
    return value if isinstance(value, str) else str(value) if isinstance(value, int) else ""


def _detail(event: str, letter: str, data: dict, labels: dict[int, str]) -> str:
    if letter == "X":
        return _text(data.get("key")).replace("_", " ")
    if event in ("assigned", "transferred", "referred"):
        return ", ".join(_text(data[k]) for k in ("staff", "team", "dept") if _text(data.get(k)))
    if event == "collab":
        changed = data.get("add") or data.get("del")
        if isinstance(changed, dict):
            changed = list(changed.values())
        return ", ".join(filter(None, (_text(v) for v in (changed or [])[:5]))) if isinstance(changed, list) else ""
    if event == "edited" and isinstance(fields := data.get("fields"), dict):
        keys = []
        for key, value in fields.items():
            keys += list(value) if key == "fields" and isinstance(value, dict) else [key]
        return ", ".join(labels.get(int(k), k) if str(k).isdigit() else str(k).capitalize() for k in keys)
    return _text(data.get("key")).replace("_", " ")


class Describer:
    """Turns rows into sentences in one language; looks up the names that a row does not carry, a batch at a time."""

    def __init__(self, t):
        self.t = t
        self.events = dict(Event.objects.values_list("pk", "name"))

    def __call__(self, rows: list) -> list[list[dict]]:
        data = [_data(r[5]) for r in rows]
        wanted: dict[str, set] = {}
        for r, d in zip(rows, data, strict=True):
            if not _text(d.get("name")):
                wanted.setdefault(r[0], set()).add(r[1])
            if not _text(d.get("person")):
                wanted.setdefault("S" if r[3] else "U", set()).add(r[3] or r[4])
        found = {letter: names(letter, ids) for letter, ids in wanted.items()}
        field_ids = {int(k) for d in data if isinstance(d.get("fields"), dict)
                     for key, value in d["fields"].items()
                     for k in (value if key == "fields" and isinstance(value, dict) else [key]) if str(k).isdigit()}
        labels = dict(FormField.objects.filter(pk__in=field_ids).values_list("pk", "label")) if field_ids else {}
        return [self._parts(r, d, found, labels) for r, d in zip(rows, data, strict=True)]

    def _parts(self, row, data, found, labels) -> list[dict]:
        letter, object_id, event_id, staff_id, user_id = row[:5]
        t, event = self.t, self.events.get(event_id, "")
        person = _text(data.get("person")) or found.get("S" if staff_id else "U", {}).get(staff_id or user_id, "")
        who = [{"t": t("Agent") + " " if staff_id else t("User") + " "}, {"t": person or "—", "b": True}]
        label, _, _, screen = TYPES.get(letter, (letter, None, None, ""))
        name = _text(data.get("name")) or found.get(letter, {}).get(object_id, "") or (f"#{object_id}" if object_id else "")
        thing = {"t": name, "b": True}
        if screen and object_id and event != "deleted":
            thing["href"] = screen.format(object_id)
        if event in SIGNING:
            slots, sentence = [who], t(SIGNING[event])
        elif event in SENTENCES:
            slots, sentence = [who, [{"t": t(label)}], [thing] if letter != "X" else []], t(SENTENCES[event])
        else:
            slots, sentence = [who, [{"t": event or "?"}], [{"t": t(label) + " "}, thing]], "%s: %s %s"
        parts: list[dict] = []
        for i, text in enumerate(sentence.split("%s")):
            if text:
                parts.append({"t": text})
            if i < len(slots):
                parts += slots[i]
        detail = _text(data.get("msg")) if event in SIGNING else _detail(event, letter, data, labels)
        if detail:
            parts.append({"t": f" ({detail})"})
        return [p for p in parts if p["t"]]


def _zone(staff: Staff):
    try:
        return ZoneInfo(staff.timezone) if staff.timezone else UTC
    except (KeyError, ValueError):
        return UTC


def _day(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


class _Filters:
    """?scope=ticket|staff|user&id= for one history; else ?type=, ?state=, ?startDate=, ?endDate= over everything."""

    def __init__(self, request, t):
        q = request.query_params
        self.scope = q.get("scope", "")
        self.order = "ASC" if q.get("order", "").upper() == "ASC" else "DESC"
        self.type = q.get("type", "") if q.get("type", "") in TYPES else ""
        self.events = dict(Event.objects.values_list("name", "pk"))
        self.state = q.get("state", "") if q.get("state", "") in self.events else "All"
        self.notice = ""
        where, self.params = ["1 = 1"], []
        if self.scope:
            if self.scope not in ("ticket", "staff", "user") or not q.get("id", "").isdigit():
                raise Problem(400, "invalid", "Unknown scope")
            number = int(q["id"])
            where.append({"ticket": "object_type = 'T' AND object_id = %s", "staff": "staff_id = %s",
                          "user": "user_id = %s"}[self.scope])
            self.params.append(number)
        else:
            if self.type:
                where.append("object_type = %s")
                self.params.append(self.type)
            if self.state != "All":
                where.append("event_id = %s")
                self.params.append(self.events[self.state])
            first, last = _day(q.get("startDate", "")), _day(q.get("endDate", ""))
            zone = _zone(request.user.staff)
            if (first and first > datetime.now(zone).date()) or (first and last and first > last):
                self.notice = t("Entered date span is invalid. Selection ignored.")
                first = last = None
            for day, sign, shift in ((first, ">=", 0), (last, "<", 1)):
                if day:
                    moment = datetime.combine(day + timedelta(days=shift), time.min, zone).astimezone(UTC)
                    where.append(f"timestamp {sign} %s")
                    self.params.append(moment.strftime("%Y-%m-%d %H:%M:%S"))
        self.where = " AND ".join(where)

    def rows(self, limit: int, offset: int) -> list:
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT {COLUMNS} FROM {table()} WHERE {self.where}"  # noqa: S608  # nosec B608
                           f" ORDER BY timestamp {self.order}, id {self.order} LIMIT %s OFFSET %s",
                           [*self.params, limit, offset])
            return cursor.fetchall()

    def count(self) -> int:
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM {table()} WHERE {self.where}", self.params)  # noqa: S608  # nosec B608
            return cursor.fetchone()[0]


def _when(value, staff) -> str:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return stamp(value, staff, seconds=True)


def _prepare(request):
    if not available():
        raise Problem(404, "plugin", "The audit table (ost_audit) does not exist")
    t = translator(request)
    return t, _Filters(request, t)


class AuditLog(AdminView):
    def get(self, request):
        t, filters = _prepare(request)
        staff = request.user.staff
        total = filters.count()
        size = staff.max_page_size or system_page_size()
        pages = max(1, -(-total // size))
        asked = request.query_params.get("p", "")
        page = min(max(int(asked), 1) if asked.isdigit() else 1, pages)
        found = filters.rows(size, (page - 1) * size)
        rows = [{"id": r[8], "parts": parts, "time": _when(r[7], staff), "ip": r[6] or ""}
                for r, parts in zip(found, Describer(t)(found), strict=True)]
        types = [{"id": "", "name": t("All")}] + [{"id": k, "name": t(v[0])} for k, v in TYPES.items()]
        states = [{"id": "All", "name": t("All")}] + [{"id": name, "name": t(name.capitalize())} for name in sorted(filters.events)]
        return Response({"active": True, "rows": rows, "total": total, "page": page, "pages": pages, "order": filters.order,
                         "types": types, "states": states, "type": filters.type, "state": filters.state,
                         "notice": filters.notice})


class _Line:
    def write(self, value):
        return value


class AuditExport(AdminView):
    def get(self, request):
        t, filters = _prepare(request)
        staff = request.user.staff
        writer = csv.writer(_Line(), delimiter=delimiter(request))
        describe = Describer(t)

        def lines():
            yield "\ufeff" + writer.writerow([t("Description"), t("Timestamp"), t("IP Address")])
            offset = 0
            while found := filters.rows(1000, offset):
                for r, parts in zip(found, describe(found), strict=True):
                    yield writer.writerow([safe_cell("".join(p["t"] for p in parts)), _when(r[7], staff), safe_cell(r[6])])
                offset += 1000

        response = StreamingHttpResponse(lines(), content_type="text/csv; charset=utf-8")
        name = f"{filters.scope or 'audit'}-audits-{datetime.now(UTC):%Y%m%d}.csv"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response
