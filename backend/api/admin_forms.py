"""Custom forms, the field editor they share with custom list properties, and the settings of one field
(class.dynamic_forms.php). Flags: what a field is for and what may be changed about it."""

import json
import re

from django.db import transaction
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import serializers
from rest_framework.response import Response

from osticket.models import Form, FormEntryValue, FormField, List, TicketPriority

from . import richtext
from .admin_common import AdminView, validated
from .admin_manage import RESOURCES, Resource, choices
from .directory import invalid
from .problems import Problem

DELETABLE, DELETED = 0x1, 0x2  # form flags
ENABLED, CLOSE_REQUIRED = 0x1, 0x4
NO_CHANGE, NO_DELETE, NO_DISABLE, FORCED_REQUIRE, FORCED_VIEW, NAME_FORCED = 0x10, 0x20, 0x80, 0x10000, 0x20000, 0x40000
MASKS = 0x700F2  # the bits that say what may not change
CLIENT_VIEW, CLIENT_EDIT, CLIENT_REQUIRED = 0x100, 0x200, 0x400
AGENT_VIEW, AGENT_EDIT, AGENT_REQUIRED = 0x1000, 0x2000, 0x4000
BOTH = CLIENT_VIEW | AGENT_VIEW | CLIENT_EDIT | AGENT_EDIT
AGENTS = AGENT_VIEW | AGENT_EDIT
MODES = {"a": ("Optional", BOTH), "b": ("Required", BOTH | CLIENT_REQUIRED | AGENT_REQUIRED),
         "c": ("Required for EndUsers", BOTH | CLIENT_REQUIRED), "d": ("Required for Agents", BOTH | AGENT_REQUIRED),
         "e": ("Internal, Optional", AGENTS), "f": ("Internal, Required", AGENTS | AGENT_REQUIRED),
         "g": ("For EndUsers Only", CLIENT_VIEW | CLIENT_EDIT | CLIENT_REQUIRED)}
TOGGLES = {"enabled": ENABLED, "visible_to_users": CLIENT_VIEW, "visible_to_agents": AGENT_VIEW,
           "required_for_users": CLIENT_REQUIRED, "required_for_agents": AGENT_REQUIRED,
           "editable_by_users": CLIENT_EDIT, "editable_by_agents": AGENT_EDIT, "required_to_close": CLOSE_REQUIRED}
BUILT_IN = {"U": "Contact Information", "T": "Ticket Details", "A": "Task Details", "C": "Company Information",
            "O": "Organization Information"}
TYPES = {"text": "Short Answer", "memo": "Long Answer", "datetime": "Date and Time", "timezone": "Timezone",
         "phone": "Phone Number", "bool": "Checkbox", "choices": "Choices", "files": "File Upload",
         "break": "Section Break", "info": "Information", "priority": "Priority Level", "department": "Department",
         "assignee": "Assignee"}
NO_DATA = {"break", "info"}
BAD_NAME = re.compile(r"(?!\d)\w+")


def field_types() -> dict[str, str]:
    return TYPES | {f"list-{row.pk}": row.name for row in List.objects.order_by("name")}


# ---- the field editor ----------------------------------------------------------------------------------------

class FieldInput(serializers.Serializer):
    id = serializers.IntegerField(required=False)
    label = serializers.CharField(required=False, allow_blank=True, max_length=255)
    name = serializers.CharField(required=False, allow_blank=True, max_length=64)
    type = serializers.CharField(required=False, max_length=255)
    sort = serializers.IntegerField(required=False, min_value=0, max_value=100_000)
    mode = serializers.ChoiceField(required=False, choices=list(MODES))
    delete = serializers.BooleanField(required=False)
    delete_data = serializers.BooleanField(required=False)


def field_row(f: FormField) -> dict:
    flags = f.flags or 0
    return {"id": f.pk, "label": f.label, "name": f.name, "type": f.type, "sort": f.sort,
            "enabled": bool(flags & ENABLED), "required": bool(flags & (CLIENT_REQUIRED | AGENT_REQUIRED)),
            "can_delete": not flags & NO_DELETE, "can_change_type": not flags & NO_CHANGE,
            "can_rename": not flags & NAME_FORCED,
            "mode": next((k for k, (_, bits) in MODES.items() if flags & 0x7700 == bits), None)}


def remove_field(field: FormField, with_data: bool) -> None:
    """A field with answers is only taken off its form, so the answers stay readable."""
    answers = FormEntryValue.objects.filter(field_id=field.pk)
    if with_data:
        answers.delete()
    if field.type not in NO_DATA and answers.exists():
        field.form, field.updated = None, timezone.now()
        field.save()
    else:
        field.delete()


def save_fields(form: Form, sent: list[dict], now, *, properties: bool = False) -> None:
    """Change, add and remove the fields of a form; `properties`: the form holds the properties of a list's items."""
    existing = {f.pk: f for f in FormField.objects.filter(form=form)}
    touched = {row.get("id") for row in sent}
    taken = {f.name.lower() for f in existing.values() if f.name and f.pk not in touched}
    last = max((f.sort for f in existing.values()), default=0)
    types = field_types()
    for index, row in enumerate(sent):
        def fail(name, message, index=index):
            raise invalid(f"fields.{index}.{name}", message)

        field = existing.get(row.get("id"))
        if "id" in row and field is None:
            fail("id", "No such field")
        if row.get("delete"):
            if field:
                if (field.flags or 0) & NO_DELETE:
                    fail("delete", "This field cannot be deleted")
                remove_field(field, row.get("delete_data", False) and not properties)
            continue
        new = field is None
        if new:
            last += 1
            flags = ENABLED | AGENTS if properties else ENABLED | MODES[row.get("mode", "a")][1]
            field = FormField(form=form, flags=flags, type="text", name="", label="", configuration="", hint="",
                              sort=last, created=now)
        flags = field.flags or 0
        kind, name = row.get("type", field.type), row.get("name", field.name).strip()
        if kind != field.type and (flags & NO_CHANGE or kind not in types):
            fail("type", "This type cannot be used here")
        if name != field.name and flags & NAME_FORCED:
            fail("name", "The variable name of this field is fixed")
        field.label = strip_tags(row.get("label", field.label)).strip()
        field.type, field.name, field.sort = kind, name, row.get("sort", field.sort)
        if not field.label:
            fail("label", "Label is required")
        if not name and flags & (CLIENT_REQUIRED | AGENT_REQUIRED):
            fail("name", "A variable name is required for required fields")
        if name and not BAD_NAME.fullmatch(name):
            fail("name", "Use letters, numbers and underscores, not starting with a number")
        if name and name.lower() in taken:
            fail("name", "Field variable name is not unique")
        if form.type == "T" and name == "subject" and kind in NO_DATA:
            fail("type", "The issue summary must be a field that takes input")
        taken.add(name.lower())
        field.updated = now
        field.save()


# ---- forms ---------------------------------------------------------------------------------------------------

class Forms(Resource):
    model = Form
    unknown = "Unknown or invalid custom form"
    actions = ("delete",)

    class Input(serializers.Serializer):
        title = serializers.CharField(required=False, allow_blank=True, max_length=255)
        instructions = serializers.CharField(required=False, allow_blank=True, max_length=512)
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
        fields = serializers.ListField(required=False, child=FieldInput(), max_length=200)

    def queryset(self):
        deleted = [pk for pk, flags in Form.objects.values_list("pk", "flags") if flags & DELETED]
        return Form.objects.filter(type__in=[*BUILT_IN, "G"]).exclude(pk__in=deleted)

    def rows(self) -> list[dict]:
        return [{"id": form.pk, "title": form.title, "type": form.type, "built_in": form.type != "G",
                 "can_delete": form.type == "G" and bool(form.flags & DELETABLE), "updated": form.updated}
                for form in self.queryset().order_by("type", "title", "pk")]

    def values(self, form) -> dict:
        return {"title": form.title if form else "", "instructions": (form.instructions or "") if form else "",
                "notes": (form.notes or "") if form else ""}

    def options(self) -> dict:
        return {"type": choices(field_types().items()), "mode": choices((k, v[0]) for k, v in MODES.items())}

    def details(self, form) -> dict:
        if form is None:
            return {}
        return {"fields": [field_row(f) for f in FormField.objects.filter(form=form).order_by("sort", "pk")]}

    def save(self, obj, data: dict):
        values = self.values(obj) | {k: v for k, v in data.items() if k != "fields"}
        title = strip_tags(values["title"]).strip()
        if not title:
            raise invalid("title", "Title is required")
        instructions = self.note(values["instructions"])
        if len(instructions) > 512:
            raise invalid("instructions", "Instructions are too long")
        now = timezone.now()
        obj = obj or Form(type="G", flags=DELETABLE, name="", created=now)
        obj.title, obj.instructions, obj.notes, obj.updated = title, instructions, self.note(values["notes"]), now
        obj.save()
        if "fields" in data:
            save_fields(obj, data["fields"], now)
        return obj

    def delete(self, pk: int) -> None:
        form = self.find(pk)
        if form.type != "G" or not form.flags & DELETABLE:
            raise Problem(409, "locked", "Built-in forms cannot be deleted")
        form.flags, form.updated = form.flags | DELETED, timezone.now()
        form.save(update_fields=["flags", "updated"])


RESOURCES["forms"] = Forms()


# ---- the settings of one field -------------------------------------------------------------------------------

# the groups of include/config/filetype.yaml; stored as {"image": "Images"}
FILE_TYPES = {"image": "Images", "audio": "Audio and Music", "text": "Text Documents", "office": "Common Office Documents",
              "video": "Video Files", "archive": "Archives"}
# key -> (kind, default, choices); settings of a type that are not listed keep what is stored
PROMPT = {"prompt": ("text", "", None)}
SETTINGS = {
    "text": {"size": ("int", 16, None), "length": ("int", 30, None),
             "validator": ("choice", "", {"": "None", "phone": "Phone Number", "email": "Email Address",
                                          "ip": "IP Address", "number": "Number",
                                          "regex": "Custom (Regular Expression)"}),
             "regex": ("text", "", None), "validator-error": ("text", "", None), "placeholder": ("text", "", None)},
    "memo": {"cols": ("int", 40, None), "rows": ("int", 4, None), "length": ("int", 0, None),
             "html": ("bool", True, None), "placeholder": ("text", "", None)},
    "phone": {"ext": ("bool", True, None), "digits": ("int", 7, None),
              "format": ("choice", "us", {"": "Unformatted", "us": "United States"})},
    "bool": {"desc": ("text", "", None)},
    "choices": {"choices": ("lines", "", None), "default": ("text", "", None), **PROMPT,
                "multiselect": ("bool", False, None)},
    "datetime": {"time": ("bool", False, None), "gmt": ("bool", False, None), "min": ("text", "", None),
                 "max": ("text", "", None), "future": ("bool", True, None)},
    "timezone": {"autodetect": ("bool", True, None), **PROMPT},
    "thread": {"attachments": ("bool", True, None)},
    "files": {"size": ("int", 0, None), "mimetypes": ("multi", {}, FILE_TYPES), "extensions": ("lines", "", None), "max": ("int", 0, None),
              "strictmimecheck": ("bool", False, None)},
    "info": {"content": ("rich", "", None)},
    "priority": {**PROMPT, "default": ("priority", "", None)},
    "department": PROMPT, "assignee": PROMPT, "state": PROMPT,
    "list": {"multiselect": ("bool", False, None),
             "widget": ("choice", "dropdown", {"dropdown": "Drop Down", "typeahead": "Typeahead",
                                               "textbox": "Text Input"}),
             "validator-error": ("text", "", None), **PROMPT, "default": ("text", "", None)},
}


def settings_of(kind: str) -> dict:
    return SETTINGS["list"] if kind.startswith("list-") else SETTINGS.get(kind, {})


def stored_settings(field: FormField) -> dict:
    try:
        found = json.loads(field.configuration or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def setting_value(key: str, kind: str, allowed, value):
    def fail(message):
        raise invalid(f"configuration.{key}", message)

    if kind == "multi":
        if not isinstance(value, list) or any(v not in allowed for v in value):
            fail("Select values from the list")
        return {v: allowed[v] for v in value}
    if kind == "bool":
        if not isinstance(value, bool):
            fail("Must be true or false")
        return value
    if isinstance(value, bool) or not isinstance(value, (str, int, type(None))):
        fail("Not a valid value")
    value = "" if value is None else str(value)
    if len(value) > 20_000:
        fail("Too long")
    if kind == "int":
        if value and not (value.isascii() and value.isdigit() and len(value) <= 9):
            fail("Enter a whole number")
        return int(value or 0)
    if kind == "rich":
        return richtext.clean(value)
    if kind == "priority" and value and not (value.isdigit() and TicketPriority.objects.filter(pk=int(value)).exists()):
        fail("Select a value from the list")
    if kind == "choice" and value not in allowed:
        fail("Select a value from the list")
    return value.replace("\r\n", "\n") if kind == "lines" else strip_tags(value).strip() if key != "regex" else value


def compiled(pattern: str) -> str:
    """Stored as a PCRE like osTicket's (/…/iu when typed bare)."""
    if not pattern:
        raise invalid("configuration.regex", "This is a required field")
    found = re.fullmatch(r"/(.*)/[imsxu]*", pattern, re.DOTALL)
    try:
        re.compile(found.group(1) if found else pattern)
    except re.error:
        raise invalid("configuration.regex", "Cannot compile this regular expression") from None
    return pattern if found else f"/{pattern}/iu"


class SettingsInput(serializers.Serializer):
    hint = serializers.CharField(required=False, allow_blank=True, max_length=512)
    configuration = serializers.DictField(required=False)
    flags = serializers.DictField(required=False, child=serializers.BooleanField())


def find_field(form_id: int, field_id: int) -> FormField:
    field = FormField.objects.filter(pk=field_id, form_id=form_id).first()
    if field is None:
        raise Problem(404, "not-found", "No such field")
    return field


def locked_toggles(field: FormField) -> set[str]:
    flags = field.flags or 0
    locked = set()
    if flags & FORCED_VIEW:
        locked |= {"visible_to_users", "visible_to_agents"}
    if flags & FORCED_REQUIRE:
        locked |= {"required_for_users", "required_for_agents"}
    if flags & NO_DISABLE:
        locked.add("enabled")
    form = Form.objects.filter(pk=field.form_id).first()
    if field.type in NO_DATA:
        locked |= {"required_for_users", "required_for_agents", "editable_by_users", "editable_by_agents"}
    if field.type in NO_DATA or form is None or form.type not in ("G", "T", "A"):
        locked.add("required_to_close")
    return locked


def settings_payload(field: FormField) -> dict:
    config, flags = stored_settings(field), field.flags or 0
    schema = settings_of(field.type)
    options = {key: choices(allowed.items()) for key, (kind, _, allowed) in schema.items() if kind in ("choice", "multi")}
    if "default" in schema and schema["default"][0] == "priority":
        options["default"] = choices((str(p.pk), p.priority_desc)
                                     for p in TicketPriority.objects.order_by("-priority_urgency"))
    return {"id": field.pk, "label": field.label, "type": field.type, "hint": field.hint or "",
            "configuration": {key: list(config.get(key) or {}) if kind == "multi" else config.get(key, default)
                              for key, (kind, default, _) in schema.items()},
            "flags": {name: bool(flags & bit) for name, bit in TOGGLES.items()},
            "locked": sorted(locked_toggles(field)), "options": options}


class FieldSettings(AdminView):
    def get(self, request, form_id: int, field_id: int):
        return Response(settings_payload(find_field(form_id, field_id)))

    @transaction.atomic
    def put(self, request, form_id: int, field_id: int):
        field = find_field(form_id, field_id)
        data = validated(SettingsInput, request)
        locked, flags = locked_toggles(field), field.flags or 0
        for name, on in data.get("flags", {}).items():
            if name not in TOGGLES:
                raise invalid(f"flags.{name}", "Unknown setting")
            bit = TOGGLES[name]
            if on == bool(flags & bit):
                continue
            if name in locked:
                raise invalid(f"flags.{name}", "This setting is fixed for this field")
            flags = flags | bit if on else flags & ~bit
        if flags & (CLIENT_REQUIRED | AGENT_REQUIRED) and not field.name:
            raise invalid("flags.required_for_agents", "Give the field a variable name before making it required")
        if "configuration" in data:
            schema, config = settings_of(field.type), stored_settings(field)
            for key, value in data["configuration"].items():
                if key not in schema:
                    raise invalid(f"configuration.{key}", "Unknown setting")
                kind, _, allowed = schema[key]
                config[key] = setting_value(key, kind, allowed, value)
            if config.get("validator") == "regex":
                config["regex"] = compiled(config.get("regex", ""))
            field.configuration = json.dumps(config, ensure_ascii=False)
        if "hint" in data:
            field.hint = "" if richtext.is_blank(data["hint"]) else richtext.clean(data["hint"])
            if len(field.hint) > 512:
                raise invalid("hint", "The help text is too long")
        field.flags, field.updated = flags, timezone.now()
        field.save()
        Form.objects.filter(pk=field.form_id).update(updated=field.updated)
        return Response(settings_payload(field))

