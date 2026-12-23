import json
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from django.utils.html import escape

from osticket.models import (
    FormEntry,
    FormEntryValue,
    FormField,
    HelpTopic,
    ListItem,
    Sla,
    Staff,
    Ticket,
    TicketCdata,
    TicketPriority,
)

from . import actions, content_i18n, field_files, sla
from . import permissions as perm
from .actions import log_event, require
from .i18n.current import say
from .problems import Problem

AGENT_VIEW, AGENT_EDIT, AGENT_REQUIRED = 0x01000, 0x02000, 0x04000
EXT_STORED = 0x2  # the value lives outside form_entry_values (name, e-mail, ...)
ENABLED = 0x1
CLIENT_VIEW, CLIENT_EDIT, CLIENT_REQUIRED = 0x100, 0x200, 0x400
STATUS_LIST = 1  # osTicket's ticket statuses: not a list of items


def list_of(field_type: str | None) -> int | None:
    kind, _, number = (field_type or "").partition("-")
    return int(number) if kind == "list" and number.isdigit() and int(number) != STATUS_LIST else None


class _Kinds(dict):
    """Field types that can be shown and set; "list-<id>" (a custom list) is a choice too."""

    def get(self, key, default=None):
        return "choice" if list_of(key) else super().get(key, default)

    def __contains__(self, key):
        return list_of(key) is not None or super().__contains__(key)


KINDS = _Kinds({"text": "text", "memo": "memo", "bool": "bool", "datetime": "date", "choices": "choice", "priority": "choice",
                "phone": "text"})
BUILTIN = ("topic", "sla", "source", "duedate")


def _choices(field: FormField) -> list[dict]:
    if field.type == "priority":
        return [{"key": str(p.pk), "name": content_i18n.priority_name(p)} for p in TicketPriority.objects.order_by("priority_urgency")]
    if number := list_of(field.type):
        items = ListItem.objects.filter(list=number).order_by("sort", "value", "pk")
        return [{"key": str(i.pk), "name": i.value} for i in items if i.status & 1]
    if field.type == "choices":
        cfg = _config(field)
        rows = []
        for line in str(cfg.get("choices", "")).splitlines():
            key, _, name = line.partition(":")
            if key.strip():
                rows.append({"key": key.strip(), "name": (name or key).strip()})
        return rows
    return []


def _config(field: FormField) -> dict:
    try:
        return json.loads(field.configuration or "{}") or {}
    except ValueError:
        return {}


def _stored_choice(raw: str) -> dict:
    try:
        data = json.loads(raw) if raw.startswith("{") else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _info(key, label, kind, value, display, choices=(), editable=True, required=False, multi=False) -> dict:
    return {"key": str(key), "label": label, "kind": kind, "multi": multi, "choices": list(choices), "value": value,
            "display": display, "required": required, "editable": editable}


def _builtin(ticket: Ticket, key: str, may_edit: bool) -> dict:
    if key == "topic":
        topics = list(HelpTopic.objects.order_by("topic"))
        names = {t.pk: content_i18n.topic_name(t) for t in topics}
        choices = [{"key": str(t.pk), "name": names[t.pk]} for t in topics if (t.flags or 0) & 2 or t.pk == ticket.topic_id]
        return _info("topic", "Help Topic", "choice", str(ticket.topic_id or ""), names.get(ticket.topic_id, ""), choices, may_edit)
    if key == "sla":
        slas = list(Sla.objects.order_by("name"))
        return _info("sla", "SLA Plan", "choice", str(ticket.sla_id or ""), content_i18n.sla_name(ticket.sla) if ticket.sla else "",
                     [{"key": str(s.pk), "name": s.name} for s in slas], may_edit)
    if key == "source":
        choices = [{"key": k, "name": n} for k, n in Ticket.SOURCES]
        return _info("source", "Ticket Source", "choice", ticket.source or "", ticket.source or "", choices, may_edit)
    due = ticket.duedate
    return _info("duedate", "Due Date", "date", due.strftime("%Y-%m-%d %H:%M") if due else "",
                 due.strftime("%Y-%m-%d %H:%M") if due else "", (), may_edit)


def _answers(ticket: Ticket):
    for entry in FormEntry.objects.filter(object_type="T", object_id=ticket.pk).order_by("sort", "pk"):
        values = {v.field_id: v for v in FormEntryValue.objects.filter(entry=entry)}
        for field in FormField.objects.filter(form=entry.form_id).order_by("sort", "pk"):
            yield entry, field, values.get(field.pk)


def _translated_items(field: FormField, choices: list[dict]) -> dict[str, str]:
    """{key: name} for the list items that have a translation; what gets stored stays the original."""
    if not list_of(field.type):
        return {}
    found = {c["key"]: content_i18n.phrase("listitem.value", int(c["key"]), c["name"]) for c in choices}
    return {key: name for key, name in found.items() if name != next(c["name"] for c in choices if c["key"] == key)}


def _custom(field: FormField, value, may_edit: bool) -> dict:
    flags = field.flags or 0
    kind = KINDS.get(field.type, "other")
    raw = (value.value if value else None) or ""
    label = content_i18n.phrase("field.label", field.pk, field.label)
    choices = _choices(field)
    translated = _translated_items(field, choices)
    choices = [c | {"name": translated.get(c["key"], c["name"])} for c in choices]
    if field.type == "files":
        held = field_files.listed(raw)
        out = _info(field.pk, label, "files", held, ", ".join(f["name"] for f in held), (),
                    may_edit and bool(flags & AGENT_EDIT), bool(flags & AGENT_REQUIRED), multi=True)
        return out | {"limits": field_files.rules(field)}
    if kind == "choice":
        key = str(value.value_id) if value and field.type == "priority" and value.value_id else raw
        names = {c["key"]: c["name"] for c in choices}
        stored = _stored_choice(raw)
        if stored:  # an item since switched off still shows what was chosen
            key = ",".join(stored)
            names |= {key: ", ".join(translated.get(str(k)) or str(v) for k, v in stored.items())}
        return _info(field.pk, label, kind, key, names.get(key, raw), choices, may_edit and (bool(flags & AGENT_EDIT) or field.type == "priority"),
                     bool(flags & AGENT_REQUIRED))
    if kind == "bool":
        return _info(field.pk, label, kind, raw == "1", "Yes" if raw == "1" else "No", (), may_edit and bool(flags & AGENT_EDIT),
                     bool(flags & AGENT_REQUIRED))
    return _info(field.pk, label, kind, raw, raw, (), kind != "other" and may_edit and bool(flags & AGENT_EDIT),
                 bool(flags & AGENT_REQUIRED))


CLOSE_REQUIRED = 0x4


def missing_required_fields(ticket: Ticket) -> list[FormField]:
    """Ticket::getMissingRequiredFields(): fields marked "required to close" that have no value, leaving out the ones
    the help topic switched off for this ticket (the "disable" list on the form entry)."""
    missing = []
    for entry in FormEntry.objects.filter(object_type="T", object_id=ticket.pk):
        try:
            off = {int(i) for i in (json.loads(entry.extra or "{}").get("disable") or [])}
        except (ValueError, AttributeError):
            off = set()
        values = {v.field_id: v.value for v in FormEntryValue.objects.filter(entry=entry)}
        for field in FormField.objects.filter(form=entry.form_id).order_by("sort", "pk"):
            if (field.flags or 0) & CLOSE_REQUIRED and field.pk not in off and values.get(field.pk) is None:
                missing.append(field)
    return missing


def listing(ticket: Ticket, staff: Staff, permissions: set[str]) -> dict:
    may = perm.EDIT in permissions
    head, forms = [], {}
    for entry, field, value in _answers(ticket):
        flags = field.flags or 0
        if not flags & AGENT_VIEW or flags & EXT_STORED:
            continue
        info = _custom(field, value, may)
        if field.name in ("subject", "priority"):
            info["editable"] = may
            head.append(info)
        elif field.type not in ("thread", "file"):
            field_files.with_urls(info, f"/api/v1/tickets/{ticket.pk}")
            forms.setdefault(entry.pk, {"title": content_i18n.form_title(entry.form), "fields": []})["fields"].append(info)
    return {"head": head, "core": [_builtin(ticket, k, may) for k in BUILTIN], "forms": [f for f in forms.values() if f["fields"]]}


@transaction.atomic
def change(ticket: Ticket, key: str, value, comments: str, staff: Staff, permissions: set[str]) -> None:
    require(permissions, perm.EDIT)
    if key in BUILTIN:
        changes = _change_builtin(ticket, key, value)
    else:
        changes = _change_answer(ticket, key, value)
    ticket.lastupdate = timezone.now()
    ticket.save()
    if key in ("sla", "duedate"):
        sla.update_est_due_date(ticket)
    log_event(ticket, staff, "edited", changes)
    if comments.strip():
        actions.post_entry(ticket, "note", f"<p>{escape(comments.strip())}</p>".replace("\n", "<br />"),
                           f"{_label(ticket, key)} updated", None, staff, permissions, "", fmt="html")


def _label(ticket: Ticket, key: str) -> str:
    if key in BUILTIN:
        return {"topic": "Help Topic", "sla": "SLA Plan", "source": "Ticket Source", "duedate": "Due Date"}[key]
    return FormField.objects.filter(pk=key).values_list("label", flat=True).first() or "Field"


def _invalid(detail: str) -> Problem:
    return Problem(422, "invalid", detail)


def _change_builtin(ticket: Ticket, key: str, value) -> dict:
    if key == "topic":
        new = None if value in ("", None) else HelpTopic.objects.filter(pk=value).first()
        if value not in ("", None) and new is None:
            raise _invalid("Invalid selection")
        old = ticket.topic_id
        if (new.pk if new else None) == old:
            raise _invalid("Help Topic is already assigned this value")
        ticket.topic = new
        return {"topic_id": [old, new.pk if new else None]}
    if key == "sla":
        new = None if value in ("", None) else Sla.objects.filter(pk=value).first()
        if value not in ("", None) and new is None:
            raise _invalid("Invalid selection")
        old = ticket.sla_id
        if (new.pk if new else None) == old:
            raise _invalid("SLA Plan is already assigned this value")
        ticket.sla = new
        return {"sla_id": [old, new.pk if new else None]}
    if key == "source":
        if value not in dict(Ticket.SOURCES):
            raise _invalid("Invalid selection")
        if ticket.source == value:
            raise _invalid("Ticket Source is already assigned this value")
        old, ticket.source = ticket.source, value
        return {"source": [old, value]}
    due = None
    if value not in ("", None):
        try:
            due = timezone.make_aware(datetime.strptime(str(value)[:16].replace("T", " "), "%Y-%m-%d %H:%M"))
        except ValueError as exc:
            raise _invalid("Enter a date as YYYY-MM-DD HH:MM") from exc
        if due <= timezone.now():
            raise _invalid("Due date must be in the future")
    old = ticket.duedate
    if old == due:
        raise _invalid("Due Date is already assigned this value")
    ticket.duedate = due
    fmt = "%Y-%m-%d %H:%M:%S"
    return {"duedate": [old.strftime(fmt) if old else None, due.strftime(fmt) if due else None]}


def convert(field: FormField, value) -> tuple[str, int | None]:
    """What a submitted value is stored as: (text, value_id)."""
    kind, flags, stored_id = KINDS.get(field.type), field.flags or 0, None
    if kind == "bool":
        text = "1" if value in (True, 1, "1", "true") else "0"
    elif kind == "choice" and isinstance(value, list) and _config(field).get("multiselect"):
        known = {c["key"]: c["name"] for c in _choices(field)}
        if any(str(v) not in known for v in value):
            raise _invalid("Invalid selection")
        text = json.dumps({str(v): known[str(v)] for v in value}) if value else ""
    elif kind == "choice":
        text = "" if value in ("", None) else str(value)
        known = {c["key"]: c["name"] for c in _choices(field)}
        if text and text not in known:
            raise _invalid("Invalid selection")
        if field.type == "priority":
            if not text:
                raise _invalid(say('%s is required', field.label))
            stored_id, text = int(text), known[text]
        elif text:
            text = json.dumps({text: known[text]})  # choices are stored as {"key":"name"}
    elif kind == "date":
        text = "" if value in ("", None) else str(value)
    else:
        text = "" if value is None else str(value).strip()
        if kind == "memo":
            text = text if text.startswith("<") else f"<p>{text}</p>" if text else ""
    if flags & AGENT_REQUIRED and not text:
        raise _invalid(say('%s is required', field.label))
    return text, stored_id


def _change_answer(ticket: Ticket, key: str, value) -> dict:
    target = next(((e, f, v) for e, f, v in _answers(ticket) if str(f.pk) == str(key)), None)
    if target is None:
        raise Problem(404, "not-found", "No such field")
    entry, field, current = target
    flags = field.flags or 0
    if field.type == "files" and flags & AGENT_EDIT:
        return _change_files(entry, field, current, value)
    kind = KINDS.get(field.type)
    if kind is None or flags & EXT_STORED or not (flags & AGENT_EDIT or field.type == "priority" or field.name == "subject"):
        raise _invalid(say('%s can not be edited', field.label))
    text, stored_id = convert(field, value)
    old = current.value if current else None
    if (old or "") == text and (field.type != "priority" or (current and current.value_id == stored_id)):
        raise _invalid(say('%s is already assigned this value', field.label))
    if current:
        FormEntryValue.objects.filter(entry=entry, field=field).update(value=text, value_id=stored_id)
    else:
        FormEntryValue.objects.create(entry=entry, field=field, value=text, value_id=stored_id)
    entry.updated = timezone.now()
    entry.save()
    cdata = TicketCdata.objects.filter(ticket=ticket).first()
    if cdata and field.name == "subject":
        cdata.subject = text
        cdata.save()
    elif cdata and field.name == "priority":
        cdata.priority = str(stored_id)
        cdata.save()
    return {"fields": {str(field.pk): [old, text]}}


def _change_files(entry: FormEntry, field: FormField, current, value) -> dict:
    old = (current.value if current else None) or ""
    chosen = field_files.choose(field, value, old)
    if (field.flags or 0) & AGENT_REQUIRED and not chosen:
        raise _invalid(say('%s is required', field.label))
    if {f["id"] for f in field_files.listed(old)} == {f.pk for f in chosen}:
        raise _invalid(say('%s is already assigned this value', field.label))
    new = field_files.write(entry, field, chosen)
    entry.updated = timezone.now()
    entry.save()
    return {"fields": {str(field.pk): [old, new]}}


__all__ = ["Staff", "change", "listing"]
