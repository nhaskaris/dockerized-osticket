"""The %{ticket.…} variables of e-mails that need more than the ticket row (Ticket::getVar()). Each is a function, so
nothing is read unless the template asks for it."""

from datetime import UTC
from zoneinfo import ZoneInfo

from babel import Locale, UnknownLocaleError
from django.utils import formats, translation

from osticket.models import (
    Config,
    FormEntry,
    FormEntryValue,
    FormField,
    HelpTopic,
    ThreadCollaborator,
    Ticket,
    TicketPriority,
)

from .. import content_i18n
from ..i18n import formats as dates
from ..phone import format_phone
from . import language
from .render import NameValue

COLLAB_ACTIVE = 0x1


class Item(dict):
    """A thing with parts that reads as its name when the template uses it whole: %{ticket.topic}."""

    def __init__(self, name: str, **parts):
        super().__init__(name=NameValue(name), **parts)
        self.name = name

    def __str__(self):
        return self.name


def _core(key: str) -> str:
    return Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first() or ""


def date(value, lang: str) -> str:
    """In the help desk's time zone, written the way the reader's language writes dates."""
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    try:
        value = value.astimezone(ZoneInfo(_core("default_timezone") or "UTC"))
    except (KeyError, ValueError):
        pass
    code = lang or _core("system_language") or "en"
    try:
        locale = Locale.parse(code.replace("-", "_"))
    except (ValueError, UnknownLocaleError):
        locale = Locale("en", "US")
    if text := dates.custom(value, "datetime", locale):
        return text
    with translation.override(code.replace("_", "-")):
        if dates.chosen()["mode"] == "24":
            return f"{formats.date_format(value, 'DATE_FORMAT')} {value:%H:%M}"
        return formats.date_format(value, "DATETIME_FORMAT")


def _phone(user_id: int) -> str:
    raw = FormEntryValue.objects.filter(entry__object_type="U", entry__object_id=user_id,
                                        field__name="phone").values_list("value", flat=True).first()
    number, _, ext = (raw or "").partition("X")
    return f"{format_phone(number)} x{ext}" if ext else format_phone(number)


def _person(staff):
    if staff is None:
        return ""
    name = " ".join(filter(None, [staff.firstname, staff.lastname])) or staff.username
    return Item(name, email=staff.email or "", phone=staff.phone or "", mobile=staff.mobile or "",
                username=staff.username, signature=staff.signature or "")


def _topic(ticket: Ticket, lang: str):
    if not ticket.topic_id:
        return ""
    from ..admin_topics import full_names

    name = content_i18n.phrase_in(lang, "topic.name", ticket.topic_id, ticket.topic.topic)
    return Item(name, fullname=lambda: full_names(list(HelpTopic.objects.all())).get(ticket.topic_id, name))


def _priority(cdata, lang: str):
    value = str((cdata.priority if cdata else "") or "")
    found = TicketPriority.objects.filter(pk=int(value)).first() if value.isdigit() else None
    if found is None:
        return ""
    name = language.word(lang, found.priority_desc)
    return Item(name, desc=name)


def answers(ticket: Ticket) -> dict:
    """The ticket's own form fields, by their variable name."""
    from ..exports import answer_text
    from ..field_files import listed
    from ..fields import _choices

    found = {}
    entries = FormEntry.objects.filter(object_type="T", object_id=ticket.pk).values_list("pk", flat=True)
    values = {(v.entry_id, v.field_id): v for v in FormEntryValue.objects.filter(entry_id__in=entries)}
    fields = {f.pk: f for f in FormField.objects.filter(pk__in=[field for _, field in values])}
    for (_, field_id), value in values.items():
        field = fields.get(field_id)
        if field is None or not field.name:
            continue

        def text(field=field, value=value):
            if field.type == "files":
                return ", ".join(f["name"] for f in listed(value.value or ""))
            names = {c["key"]: c["name"] for c in _choices(field)}
            return answer_text(field.type, names, value.value, value.value_id)

        found[field.name.lower()] = text
    return found


def ticket(ticket: Ticket, owner, cdata, base: str, lang: str) -> dict:
    def recipients():
        others = ThreadCollaborator.objects.filter(thread__object_id=ticket.pk, thread__object_type="T").select_related("user")
        names = [owner.name] if owner else []
        return ", ".join(names + [c.user.name for c in others if c.flags & COLLAB_ACTIVE and c.user])

    def assigned():
        team = content_i18n.phrase_in(lang, "team.name", ticket.team.pk, ticket.team.name) if ticket.team_id else ""
        return " / ".join(filter(None, [str(_person(ticket.staff)) if ticket.staff_id else "", team]))

    def user():
        if owner is None:
            return ""
        address = owner.default_email.address if owner.default_email else ""
        return Item(owner.name, email=address, phone=lambda: _phone(owner.pk))

    def team():
        if not ticket.team_id:
            return ""
        lead = ticket.team.lead if ticket.team.lead_id else None
        return Item(content_i18n.phrase_in(lang, "team.name", ticket.team.pk, ticket.team.name), lead=_person(lead))

    closed = bool(ticket.status and ticket.status.state == "closed")
    return {
        "create_date": lambda: date(ticket.created, lang),
        "due_date": lambda: date(ticket.duedate or ticket.est_duedate, lang),
        "close_date": lambda: date(ticket.closed, lang) if closed else "",
        "last_update": lambda: date(ticket.lastupdate, lang),
        "topic": lambda: _topic(ticket, lang),
        "priority": lambda: _priority(cdata, lang),
        "staff": lambda: _person(ticket.staff) if ticket.staff_id else "",
        "team": team,
        "assigned": assigned,
        "user": user,
        "phone": lambda: _phone(owner.pk) if owner else "",
        "phone_number": lambda: _phone(owner.pk) if owner else "",
        "recipients": recipients,
        "client_link": f"{base}/view.php?t={ticket.number or ''}",
    }
