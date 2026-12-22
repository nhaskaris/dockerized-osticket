"""The lines between the messages of a ticket ("Ann assigned this to ..."), worded as osTicket words them, and pictures."""

import hashlib
import html
import json

from osticket.models import Department, Staff, Team, ThreadEvent, TicketStatus, User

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
