"""The installed plugins and running them. The registry lives in the config table (namespace "pyplugins", which the PHP side
never reads) and is looked up every time something happens, so installing, enabling or updating needs no restart. Each
upload gets a folder of its own under OST_PLUGINS_DIR, imported under its own module name."""

import json
import logging
import threading
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from osticket.models import (
    Config,
    FormEntry,
    FormEntryValue,
    FormField,
    List,
    ListItem,
    ThreadCollaborator,
    ThreadEntry,
    Ticket,
    TicketCdata,
    UserEmail,
)
from osticket_plugin import (
    Draft,
    Event,
    Message,
    PasswordDraft,
    Refused,
    Request,
    SignedIn,
    SignInDraft,
    loading,
)

from .hooks import after_commit
from .mail.secrets import decrypt, encrypt
from .problems import Problem

NAMESPACE = "pyplugins"
MAX_FAILURES = 10
log = logging.getLogger("api.plugins")
_state = threading.local()


def _json(text):
    try:
        data = json.loads(text or "")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _item(row) -> dict:
    """A list item with its properties under the property's variable name."""
    properties = _json(row.properties)
    names = {str(f.pk): f.name or str(f.pk) for f in FormField.objects.filter(form__type=f"L{row.list_id}")}
    return {"id": row.pk, "value": row.value, "properties": {names.get(k, k): v for k, v in properties.items()}}


def directory(plugin_id: str, digest: str) -> Path:
    return Path(settings.OST_PLUGINS_DIR) / plugin_id / digest


def registry() -> dict[str, dict]:
    if not settings.OST_PLUGINS_ENABLED:
        return {}
    return all_rows()


def all_rows() -> dict[str, dict]:
    return {key: json.loads(value) for key, value in
            Config.objects.filter(namespace=NAMESPACE).order_by("key").values_list("key", "value")}


@transaction.atomic
def update(plugin_id: str, change) -> dict:
    """Run change(row) under a row lock and store it."""
    stored = Config.objects.select_for_update().filter(namespace=NAMESPACE, key=plugin_id).first()
    if stored is None:
        raise Problem(404, "not-found", "No such plugin")
    row = json.loads(stored.value)
    change(row)
    Config.objects.filter(pk=stored.pk).update(value=json.dumps(row), updated=timezone.now())
    return row


def secret_key(plugin_id: str) -> str:
    return f"plugin:{plugin_id}"


def seal(plugin_id: str, value: str) -> str:
    return encrypt(value, secret_key(plugin_id))


def opened_settings(plugin_id: str, row: dict, stored: dict) -> dict:
    out = {}
    for item in row["manifest"].get("settings", []):
        value = stored.get(item["key"], item.get("default", False if item["type"] == "bool" else ""))
        if item["type"] == "secret" and value:
            value = decrypt(value, secret_key(plugin_id)) or ""
        out[item["key"]] = value
    return out


def _running(kind: str, name: str):
    """(plugin id, function, settings) for every enabled instance of every enabled plugin that asked for this."""
    for plugin_id, row in registry().items():
        if not row["enabled"] or f"{kind}:{name}" not in row["handlers"]:
            continue
        instances = [i for i in row["instances"].values() if i["enabled"]]
        if not instances:
            continue
        try:
            module = loading.load_module(directory(plugin_id, row["digest"]), f"ost_plugin_{row['digest']}")
        except Exception as exc:  # noqa: BLE001 - a broken plugin must not break the help desk
            _failed(plugin_id, exc)
            continue
        for instance in instances:
            for function in loading.handlers(module).get(f"{kind}:{name}", []):
                yield plugin_id, function, opened_settings(plugin_id, row, instance["settings"])


def _wants(row: dict, kind: str, name: str) -> bool:
    return f"{kind}:{name}" in row["handlers"]


def listening(kind: str, name: str) -> bool:
    return any(row["enabled"] and _wants(row, kind, name) for row in registry().values())


def _call(plugin_id: str, function, argument) -> None:
    was, _state.inside = getattr(_state, "inside", False), True
    try:
        with transaction.atomic():
            function(argument)
    except Refused:
        raise
    except Exception as exc:  # noqa: BLE001
        _failed(plugin_id, exc)
    else:
        if registry().get(plugin_id, {}).get("failures"):
            update(plugin_id, lambda row: row.update(failures=0))
    finally:
        _state.inside = was


def _failed(plugin_id: str, exc: Exception) -> None:
    log.error("Plugin %s failed", plugin_id, exc_info=exc)

    def change(row):
        row["failures"] = row.get("failures", 0) + 1
        row["error"] = f"{type(exc).__name__}: {exc}"[:500]
        if row["failures"] >= MAX_FAILURES:
            row["enabled"] = False

    update(plugin_id, change)


def emit(event: str, ticket_id: int, entry_id: int | None = None) -> None:
    """Tell the plugins, once the change is saved. What a plugin does itself raises no further events."""
    if not getattr(_state, "inside", False):
        after_commit(lambda: _deliver(event, ticket_id, entry_id))


def _deliver(event: str, ticket_id: int, entry_id: int | None) -> None:
    for plugin_id, function, values in _running("on", event):
        ticket = Ticket.objects.filter(pk=ticket_id).select_related("status", "dept", "topic", "user").first()
        if ticket is None:
            return
        entry = ThreadEntry.objects.filter(pk=entry_id).first() if entry_id else None
        message = Message(entry.body, entry.poster or "", bool(entry.staff_id)) if entry else None
        _call(plugin_id, function, Event(event, TicketContext(ticket, plugin_id), values, message,
                                         logging.getLogger(f"plugin.{plugin_id}")))


def check(name: str, result=None, **draft):
    """Let the plugins look at something before it is saved; the one that refuses answers the request with 422."""
    result = result or Draft(**draft)
    if getattr(_state, "inside", False):
        return result
    for plugin_id, function, values in _running("check", name):
        result.settings, result.log = values, logging.getLogger(f"plugin.{plugin_id}")
        try:
            _call(plugin_id, function, result)
        except Refused as exc:
            raise Problem(422, "refused-by-plugin", str(exc) or "Refused", errors={"plugin": [str(exc)]}) from None
    return result


def sign_in_check(request, kind: str, username: str) -> None:
    from .clientip import client_ip

    token = request.data.get("challenge")
    check("sign_in.before", SignInDraft(kind, username, client_ip(request), token if isinstance(token, str) else ""))


def must_change_password(kind: str, username: str, password: str, changed) -> bool:
    age = (timezone.now() - changed).days if changed else None
    return check("sign_in.after", SignedIn(kind, username, password, age)).new_password_required


class PasswordCheck:
    """AUTH_PASSWORD_VALIDATORS entry, so every place that sets a password asks the plugins."""

    def validate(self, password, user=None):
        draft = PasswordDraft(password, getattr(user, "username", "") or "")
        try:
            check("password.before_set", draft)
        except Problem as exc:
            raise ValidationError(exc.detail) from None

    def get_help_text(self):
        return ""


def challenges() -> list[dict]:
    out = []
    for plugin_id, function, values in _running("challenge", "show"):
        try:
            if shown := function(values):
                out.append(dict(shown))
        except Exception as exc:  # noqa: BLE001
            _failed(plugin_id, exc)
    return out


def identify(request) -> str:
    from .clientip import client_ip

    headers = {key.lower(): value for key, value in request.headers.items()}
    for plugin_id, function, values in _running("identify", "request"):
        try:
            if name := function(Request(headers, client_ip(request), values)):
                return str(name)
        except Exception as exc:  # noqa: BLE001
            _failed(plugin_id, exc)
    return ""


def storage_for(code: str):
    """(store, settings) of the enabled plugin that keeps files of this kind, or None."""
    for plugin_id, cls, values in _running("storage", code):
        try:
            return cls(), values
        except Exception as exc:  # noqa: BLE001
            _failed(plugin_id, exc)
    return None


def new_file_storage():
    """(code, store, settings) of the plugin that takes new files, or None: they go to the database."""
    for plugin_id, row in registry().items():
        for handler in row["handlers"]:
            if handler.startswith("storage:"):
                for owner, cls, values in _running("storage", handler.partition(":")[2]):
                    if owner == plugin_id and values.get("new_files"):
                        return handler.partition(":")[2], cls(), values
    return None


class TicketContext:
    """The ticket as a plugin sees it; osticket_plugin.testing.FakeTicket offers the same."""

    def __init__(self, ticket: Ticket, plugin_id: str):
        self._ticket, self._plugin = ticket, plugin_id
        cdata = TicketCdata.objects.filter(ticket=ticket).first()
        user = ticket.user
        self.id, self.number, self.source = ticket.pk, ticket.number or "", ticket.source or ""
        self.subject = (cdata.subject if cdata else "") or ""
        self.status = ticket.status.name if ticket.status else ""
        self.department = ticket.dept.name if ticket.dept else ""
        self.topic = ticket.topic.topic if ticket.topic else ""
        self.priority = self.field("priority")
        self.requester_name = user.name if user else ""
        self.requester_email = user.default_email.address if user and user.default_email else ""

    def _find(self, name: str):
        for entry in FormEntry.objects.filter(object_type="T", object_id=self._ticket.pk).order_by("sort", "pk"):
            if field := FormField.objects.filter(form=entry.form_id, name=name).first():
                return entry, field
        return None, None

    def field(self, name: str) -> str:
        entry, field = self._find(name)
        value = FormEntryValue.objects.filter(entry=entry, field=field).first() if field else None
        text = (value.value if value else "") or ""
        if text.startswith("{"):
            try:
                return ", ".join(str(v) for v in json.loads(text).values())
            except ValueError:
                pass
        return text

    def set_field(self, name: str, value) -> None:
        from . import fields

        entry, field = self._find(name)
        if field is None or field.type not in fields.KINDS:
            raise ValueError(f"The ticket has no field named {name!r} that a plugin can set")
        text, value_id = fields.convert(field, value)
        rows = FormEntryValue.objects.filter(entry=entry, field=field)
        if rows.exists():
            rows.update(value=text, value_id=value_id)
        else:
            FormEntryValue.objects.create(entry=entry, field=field, value=text, value_id=value_id)
        if field.name == "subject":
            TicketCdata.objects.filter(ticket=self._ticket).update(subject=text)

    def fields_list(self) -> list[dict]:
        """Every answered custom field, newest form first: name, label, type, list_id and the chosen list item."""
        out = []
        for entry in FormEntry.objects.filter(object_type="T", object_id=self._ticket.pk).order_by("-pk"):
            for field in FormField.objects.filter(form=entry.form_id).order_by("sort", "pk"):
                value = FormEntryValue.objects.filter(entry=entry, field=field).first()
                if value is None:
                    continue
                kind, _, number = (field.type or "").partition("-")
                list_id = int(number) if kind == "list" and number.isdigit() else None
                item = None
                if list_id:
                    chosen = _json(value.value)
                    key = next(iter(chosen), None) if chosen else value.value_id
                    row = ListItem.objects.filter(list=list_id, pk=key).first() if str(key).isdigit() else None
                    item = _item(row) if row else None
                out.append({"name": field.name or "", "label": field.label or "", "type": field.type, "list_id": list_id,
                            "item": item})
        return out

    def list_items(self, name_or_id) -> list[dict]:
        wanted = str(name_or_id).strip()
        found = (List.objects.filter(pk=int(wanted)) if wanted.isdigit() else List.objects.filter(name__iexact=wanted)).first()
        return [_item(row) for row in ListItem.objects.filter(list=found).order_by("sort", "pk")] if found else []

    def _collaborators(self):
        from . import actions

        return ThreadCollaborator.objects.filter(thread=actions.thread_of(self._ticket)).select_related(
            "user", "user__default_email")

    def _collaborator(self, email: str):
        return next((c for c in self._collaborators()
                     if c.user and c.user.default_email and c.user.default_email.address.lower() == email.lower()), None)

    def collaborator_emails(self) -> list[str]:
        return [c.user.default_email.address.lower() for c in self._collaborators() if c.user and c.user.default_email]

    def set_collaborator_active(self, email: str, active: bool) -> None:
        if row := self._collaborator(email):
            flags = row.flags | 1 if active else row.flags & ~1
            ThreadCollaborator.objects.filter(pk=row.pk).update(flags=flags, updated=timezone.now())

    def remove_collaborator(self, email: str) -> None:
        from . import actions
        from .mail.notices import system_actor

        if row := self._collaborator(email):
            actions.log_event(self._ticket, system_actor(), "collab", {"del": {str(row.user_id): {"name": row.user.name}}})
            ThreadCollaborator.objects.filter(pk=row.pk).delete()

    def link_for(self, email: str) -> str:
        from .mail.notices import ticket_link

        owner = UserEmail.objects.filter(address__iexact=email).select_related("user").first()
        return ticket_link(self._ticket, owner.user if owner else self._ticket.user, with_token=False)

    def send_mail(self, email: str, subject: str, html: str) -> bool:
        """From the address of the ticket's department."""
        from .mail import smtp
        from .mail.notices import sending_address
        from .mail.text import html_to_text

        sender = sending_address(self._ticket.dept)
        if sender is None:
            return False
        message = EmailMessage()
        message["From"], message["To"] = formataddr((sender.name, sender.email)), email
        message["Subject"], message["Date"] = " ".join(subject.split()), formatdate(localtime=False)
        message.set_content(html_to_text(html))
        message.add_alternative(html, subtype="html")
        return smtp.send(sender.pk, message, [email], sender.email)

    def add_collaborator(self, email: str, name: str = "", active: bool = True) -> bool:
        from . import actions, create
        from .mail.notices import system_actor

        system = system_actor()
        user = create.find_or_create_user(system, None, name or email.split("@")[0], email)
        thread = actions.thread_of(self._ticket)
        if user.pk == self._ticket.user_id or ThreadCollaborator.objects.filter(thread=thread, user_id=user.pk).exists():
            return False
        now = timezone.now()
        ThreadCollaborator.objects.create(thread=thread, user=user, flags=3 if active else 2, role="M", created=now,
                                          updated=now)
        actions.log_event(self._ticket, system, "collab", {"add": {str(user.pk): {"name": user.name}}})
        return True

    def add_note(self, text: str, title: str = "") -> None:
        from . import actions

        now = timezone.now()
        ThreadEntry.objects.create(
            thread=actions.thread_of(self._ticket), pid_id=None, staff=None, user=None, type=ThreadEntry.NOTE, flags=0,
            poster=self._plugin, source="", title=title[:255], body=actions.plain_body(text), format="html", ip_address="",
            created=now, updated=now)
