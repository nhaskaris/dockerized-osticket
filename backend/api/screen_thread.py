"""The lines between the messages of a ticket ("Ann assigned this to ..."), worded as osTicket words them, and pictures."""

import hashlib
import html
import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from django.utils.html import strip_tags

from osticket.models import (
    Config,
    Department,
    FormField,
    HelpTopic,
    Sla,
    Staff,
    Team,
    ThreadEvent,
    TicketStatus,
    User,
)

from .profile import avatar_source, avatar_url

SIMPLE = {"created": "{who} created this", "closed": "{who} closed this", "reopened": "{who} reopened",
          "released": "{who} released ticket assignment", "overdue": "{who} flagged this as overdue",
          "resent": "{who} resent a previous response", "edited": "{who} edited this"}


def gravatar(email: str) -> str:
    source, mode = avatar_source()
    if source != "gravatar" or not email:
        return ""
    return f"https://www.gravatar.com/avatar/{hashlib.md5(email.lower().encode(), usedforsecurity=False).hexdigest()}?s=80&d={mode}"


def _data(event: ThreadEvent) -> dict:
    try:
        data = json.loads(event.data or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _name(value) -> str:
    """Names are stored as {"first":..,"last":..}, a plain string, or [id, name]."""
    if isinstance(value, dict):
        value = value.get("name", value)
    if isinstance(value, dict):
        return " ".join(str(v) for v in value.values() if v)
    if isinstance(value, list):
        return str(value[-1]) if value else ""
    return str(value or "")


def _staff_name(staff) -> str:
    return " ".join(filter(None, [staff.firstname, staff.lastname])) or staff.username if staff else ""


def _lookup(model, value, field: str) -> str:
    if isinstance(value, list):
        return str(value[-1]) if value else ""
    row = model.objects.filter(pk=value).first() if str(value).isdigit() else None
    return str(getattr(row, field)) if row else str(value or "")


BUILTIN = {"topic_id": "Help Topic", "sla_id": "SLA Plan", "source": "Ticket Source", "duedate": "Due Date"}
LOOKUPS = {"topic_id": (HelpTopic, "topic"), "sla_id": (Sla, "name")}


def _due(value) -> str:
    """A due date is logged in UTC; it is shown in the help desk's time zone."""
    try:
        when = datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
        zone = Config.objects.filter(namespace="core", key="default_timezone").values_list("value", flat=True).first()
        return when.astimezone(ZoneInfo(zone or "UTC")).strftime("%Y-%m-%d %H:%M")
    except (ValueError, KeyError):
        return str(value)


def _shown(key: str, field, value) -> str:
    """One side of a change as text."""
    if value in (None, "", []):
        return "—"
    if key in LOOKUPS:
        return _lookup(LOOKUPS[key][0], value, LOOKUPS[key][1])
    if key == "duedate":
        return _due(value)
    if isinstance(value, list):  # [name, id]
        value = value[0] if len(value) == 2 else ", ".join(map(str, value))
    if field is not None and field.type == "bool":
        return "Yes" if str(value) == "1" else "No"
    if isinstance(value, str) and value.startswith("{"):  # a choice, stored as {"key":"name"}
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if isinstance(value, dict):
        value = ", ".join(map(str, value.values()))
    text = " ".join(html.unescape(strip_tags(str(value))).split())
    return text[:80] + "…" if len(text) > 80 else text or "—"


def _changes(data: dict) -> list[str]:
    """What an edit changed, "Label: old → new" for each; the values are escaped."""
    fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
    found = {str(f.pk): f for f in FormField.objects.filter(pk__in=[int(k) for k in fields if str(k).isdigit()])}
    out = []
    for key, pair in [*((k, data[k]) for k in BUILTIN if k in data), *fields.items()]:
        if not (isinstance(pair, list) and len(pair) == 2):
            continue
        old, new = pair
        if new is None and isinstance(old, list):  # osTicket logged this for a priority that had not changed
            continue
        field = found.get(str(key))
        label = BUILTIN.get(key) or (field.label if field else str(key))
        if field is not None and field.type == "files":
            out.append(f"{html.escape(label)} changed")
            continue
        before, after = _shown(key, field, old), _shown(key, field, new)
        if before != after:
            out.append(f"{html.escape(label)}: {html.escape(before)} → <strong>{html.escape(after)}</strong>")
    return out


def describe(event: ThreadEvent, who: str) -> str:
    """HTML of one line; every name in it is escaped."""
    kind, data = event.event.name if event.event else "", _data(event)
    b = lambda text: f"<strong>{html.escape(str(text))}</strong>"  # noqa: E731
    by = f"<b>{html.escape(who)}</b>"
    if kind == "assigned":
        if data.get("claim"):
            return f"{by} claimed this"
        if "staff" in data:
            return f"{by} assigned this to {b(_lookup_staff(data['staff']))}"
        return f"{by} assigned this to {b(_lookup(Team, data.get('team'), 'name'))}"
    if kind == "referred":
        if "staff" in data:
            target = _lookup_staff(data["staff"])
        elif "team" in data:
            target = _lookup(Team, data["team"], "name")
        else:
            target = _lookup(Department, data.get("dept"), "name")
        return f"{by} referred this to {b(target)}"
    if kind == "transferred":
        return f"{by} transferred this to {b(_lookup(Department, event.dept_id, 'name'))}"
    if kind == "collab":
        for key, verb in (("add", "added {} as collaborators"), ("del", "removed {} from the collaborators")):
            if names := data.get(key):
                people = names.values() if isinstance(names, dict) else names
                return f"{by} " + verb.format(b(", ".join(_name(p) for p in people)))
        return f"{by} changed the collaborators"
    if kind == "edited":
        if "owner" in data:
            return f"{by} changed ownership to {b(_lookup(User, data['owner'], 'name'))}"
        if "status" in data:
            return f"{by} changed the status to {b(_lookup(TicketStatus, data['status'], 'name'))}"
        if changes := _changes(data):
            return f"{by} edited this — {'; '.join(changes)}"
    if kind == "closed" and "status" in data:
        return f"{by} closed this with status {b(_lookup(TicketStatus, data['status'], 'name'))}"
    if kind in ("merged", "linked", "unlinked"):
        verb = {"merged": "merged this ticket with", "linked": "linked this ticket with", "unlinked": "unlinked this ticket from"}[kind]
        return f"{by} {verb} {b(data.get('ticket', ''))}"
    return SIMPLE.get(kind, "{who} " + html.escape(kind)).format(who=by)


def _lookup_staff(value) -> str:
    if isinstance(value, list):
        return str(value[-1]) if value else ""
    return _staff_name(Staff.objects.filter(pk=value).first()) if str(value).isdigit() else str(value or "")


def event_lines(thread) -> list[dict]:
    if thread is None:
        return []
    out = []
    events = ThreadEvent.objects.filter(thread=thread, annulled=0).exclude(event__name="viewed")
    events = list(events.select_related("event", "staff").order_by("timestamp", "pk"))
    agents = {s.pk: s for s in Staff.objects.filter(pk__in=[e.uid for e in events if e.uid_type == "S"])}
    for event in events:
        agent = agents.get(event.uid) if event.uid_type == "S" else None
        who = _staff_name(agent) or event.username or "SYSTEM"
        out.append({"id": event.pk, "html": describe(event, who), "created": event.timestamp, "who": who,
                    "avatar": avatar_url(agent) if agent else ""})
    return out
