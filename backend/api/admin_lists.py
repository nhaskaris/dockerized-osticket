"""Custom lists and their items (class.list.php). The ticket status list is one of them: its items are the ticket
statuses. The list screen also adds, renames and removes the property fields of its items; the settings of a field are
not edited here."""

import csv
import html
import io
import json

from django.db import transaction
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import serializers, status
from rest_framework.response import Response

from osticket.models import Form, FormField, List, ListItem, Ticket, TicketStatus

from .admin_common import AdminView, BulkInput, each, validated
from .admin_manage import RESOURCES, Resource, choices, core
from .directory import invalid
from .fields import KINDS, convert
from .problems import Problem

LOCK_EDIT, LOCK_ADD, LOCK_DELETE, NO_ABBREV = 0x1, 0x2, 0x4, 0x8
ENABLED, INTERNAL = 0x1, 0x2
FIELD_ENABLED, AGENT_VIEW, AGENT_EDIT = 0x1, 0x200, 0x1000
SORT_MODES = {"Alpha": "Alphabetical", "-Alpha": "Alphabetical (Reversed)", "SortCol": "Manually Sorted"}
FIELD_TYPES = {"text": "Short Answer", "memo": "Long Answer", "bool": "Checkbox", "choices": "Choices",
               "datetime": "Date and Time", "phone": "Phone Number"}
STATES = {"open": "Open", "closed": "Closed"}
BAD_NAME = set(".{}'\"`; ")


def stored_text(value: str) -> str:
    return html.escape(strip_tags(value).strip(), quote=True)


def shown_text(value: str | None) -> str:
    return html.unescape(value or "")


def is_status_list(row) -> bool:
    return row.type == "ticket-status"


def property_fields(row) -> list[FormField]:
    return list(FormField.objects.filter(form__type=f"L{row.pk}").order_by("sort", "pk"))


class FieldInput(serializers.Serializer):
    id = serializers.IntegerField(required=False)
    label = serializers.CharField(required=False, allow_blank=True, max_length=255)
    name = serializers.CharField(required=False, allow_blank=True, max_length=64)
    type = serializers.ChoiceField(required=False, choices=list(FIELD_TYPES))
    sort = serializers.IntegerField(required=False, min_value=0, max_value=100_000)
    delete = serializers.BooleanField(required=False)


class Lists(Resource):
    model = List
    unknown = "Unknown or invalid custom list"
    actions = ("delete",)

    class Input(serializers.Serializer):
        name = serializers.CharField(required=False, allow_blank=True, max_length=255)
        name_plural = serializers.CharField(required=False, allow_blank=True, max_length=255)
        sort_mode = serializers.ChoiceField(required=False, choices=list(SORT_MODES))
        notes = serializers.CharField(required=False, allow_blank=True, max_length=65535)
        fields = serializers.ListField(required=False, child=FieldInput(), max_length=100)

    def rows(self) -> list[dict]:
        def count(row):
            return TicketStatus.objects.count() if is_status_list(row) else ListItem.objects.filter(list=row).count()

        return [{"id": r.pk, "name": shown_text(r.name), "items": count(r), "locked": bool(r.masks & LOCK_DELETE),
                 "created": r.created, "updated": r.updated} for r in List.objects.order_by("name")]

    def values(self, r) -> dict:
        return {"name": shown_text(r.name) if r else "", "name_plural": shown_text(r.name_plural) if r else "",
                "sort_mode": r.sort_mode if r else "Alpha", "notes": (r.notes or "") if r else ""}

    def options(self) -> dict:
        return {"sort_mode": choices(SORT_MODES.items()), "field_type": choices(FIELD_TYPES.items())}

    def details(self, r) -> dict:
        if r is None:
            return {}
        return {"fields": [{"id": f.pk, "label": f.label, "name": f.name, "type": f.type, "sort": f.sort}
                           for f in property_fields(r)],
                "can": {"edit": not r.masks & LOCK_EDIT, "add": not r.masks & LOCK_ADD,
                        "delete": not r.masks & LOCK_DELETE, "abbreviation": not r.masks & NO_ABBREV},
                "is_status_list": is_status_list(r)}

    def save(self, obj, data: dict):
        values = self.values(obj) | {k: v for k, v in data.items() if k != "fields"}
        name, plural = stored_text(values["name"]), stored_text(values["name_plural"])
        locked = obj is not None and obj.masks & LOCK_EDIT
        if locked:
            name, plural = obj.name, obj.name_plural
        elif not name:
            raise invalid("name", "Name is required")
        elif List.objects.filter(name__iexact=name).exclude(pk=obj.pk if obj else None).exists():
            raise invalid("name", "Name already in use")
        now = timezone.now()
        obj = obj or List(created=now, masks=0, configuration="", type=None)
        obj.name, obj.name_plural, obj.sort_mode = name, plural or None, values["sort_mode"]
        obj.notes, obj.updated = self.note(values["notes"]), now
        obj.save()
        form = Form.objects.filter(type=f"L{obj.pk}").first() or Form.objects.create(
            type=f"L{obj.pk}", flags=0, title=f"{shown_text(obj.name)} Properties", instructions="", name="",
            notes="", created=now, updated=now)
        if "fields" in data:
            save_fields(form, data["fields"], now)
        return obj

    def delete(self, pk: int) -> None:
        row = self.find(pk)
        if row.masks & LOCK_DELETE:
            raise Problem(409, "locked", "This list cannot be deleted")
        if FormField.objects.filter(type=f"list-{row.pk}").exists():
            raise Problem(409, "in-use", "A form field uses this list")
        forms = Form.objects.filter(type=f"L{row.pk}")
        FormField.objects.filter(form__in=forms).delete()
        forms.delete()
        ListItem.objects.filter(list=row).update(list=None)
        row.delete()


def save_fields(form, sent: list[dict], now) -> None:
    existing = {f.pk: f for f in FormField.objects.filter(form=form)}
    taken = {f.name.lower() for f in existing.values() if f.name and f.pk not in {row.get("id") for row in sent}}
    last = max((f.sort for f in existing.values()), default=0)
    for index, row in enumerate(sent):
        field = existing.get(row.get("id"))
        if "id" in row and field is None:
            raise invalid(f"fields.{index}", "No such field")
        if row.get("delete"):
            if field:
                field.delete()
            continue
        if field is None:
            last += 1
            field = FormField(form=form, flags=FIELD_ENABLED | AGENT_VIEW | AGENT_EDIT, type="text", name="",
                              label="", configuration="", hint="", sort=last, created=now)
        field.label = strip_tags(row.get("label", field.label)).strip()
        field.name = row.get("name", field.name).strip()
        field.type, field.sort = row.get("type", field.type), row.get("sort", field.sort)
        if not field.label:
            raise invalid(f"fields.{index}.label", "A label is required")
        if BAD_NAME & set(field.name):
            raise invalid(f"fields.{index}.name", "Use letters and numbers only")
        if field.name and field.name.lower() in taken:
            raise invalid(f"fields.{index}.name", "Field variable name is not unique")
        taken.add(field.name.lower())
        field.updated = now
        field.save()


RESOURCES["lists"] = Lists()


# ---- items ---------------------------------------------------------------------------------------------------

class ItemInput(serializers.Serializer):
    value = serializers.CharField(required=False, allow_blank=True, max_length=255)
    abbreviation = serializers.CharField(required=False, allow_blank=True, max_length=255)
    enabled = serializers.BooleanField(required=False)
    sort = serializers.IntegerField(required=False, min_value=0, max_value=1_000_000)
    properties = serializers.DictField(required=False)
    state = serializers.ChoiceField(required=False, choices=list(STATES))
    description = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    allow_reopen = serializers.BooleanField(required=False)
    reopen_status_id = serializers.IntegerField(required=False, min_value=0)


def parse(text: str | None) -> dict:
    try:
        found = json.loads(text or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def status_properties(item: TicketStatus, fields: list[FormField]) -> dict:
    """PHP stores a property under its field id or, for the built-in ones, under its name."""
    raw = parse(item.properties)
    for field in fields:
        if field.name and str(field.pk) in raw:
            raw[field.name] = raw.pop(str(field.pk))
    return raw


class Items:
    """The items of one list, either list_items rows or the ticket statuses."""

    def __init__(self, pk: int):
        self.list = RESOURCES["lists"].find(pk)
        self.statuses = is_status_list(self.list)
        self.fields = property_fields(self.list)

    def rows(self):
        order = {"Alpha": "value", "-Alpha": "-value", "SortCol": "sort"}.get(self.list.sort_mode, "value")
        if self.statuses:
            return TicketStatus.objects.order_by(order.replace("value", "name"), "pk")
        return ListItem.objects.filter(list=self.list).order_by(order, "pk")

    def find(self, item_id: int):
        found = self.rows().filter(pk=item_id).first()
        if found is None:
            raise Problem(404, "not-found", "No such list item")
        return found

    def custom(self) -> list[FormField]:
        """The property fields an agent fills in; a status's state and description are sent on their own."""
        skip = {"state", "description"} if self.statuses else set()
        return [f for f in self.fields if f.type in KINDS and f.name not in skip]

    def shape(self, item) -> dict:
        if item is None:
            base = {"value": "", "enabled": True, "sort": 0, "properties": {}}
            return base | ({"state": "open", "description": ""} if self.statuses else {"abbreviation": ""})
        if self.statuses:
            props = status_properties(item, self.fields)
            out = {"id": item.pk, "value": item.name, "enabled": bool(item.mode & ENABLED), "sort": item.sort,
                   "state": item.state, "description": props.get("description") or "",
                   "internal": bool(item.mode & INTERNAL), "is_default": item.pk == core("default_ticket_status_id")}
            if item.state == "closed":
                out |= {"allow_reopen": bool(props.get("allowreopen")),
                        "reopen_status_id": int(props.get("reopenstatus") or 0)}
        else:
            props = parse(item.properties)
            out = {"id": item.pk, "value": item.value, "enabled": bool(item.status & ENABLED), "sort": item.sort,
                   "abbreviation": item.extra or "", "internal": bool(item.status & INTERNAL)}
        out["properties"] = {str(f.pk): props.get(str(f.pk), props.get(f.name)) for f in self.custom()
                             if str(f.pk) in props or (f.name and f.name in props)}
        return out

    def property_values(self, sent: dict) -> dict:
        known = {str(f.pk): f for f in self.custom()} | {f.name: f for f in self.custom() if f.name}
        out = {}
        for key, value in sent.items():
            field = known.get(str(key))
            if field is None:
                raise invalid(f"properties.{key}", "No such property")
            text, _ = convert(field, value)
            out[str(field.pk)] = parse(text) if field.type == "choices" and text else text
        return out

    def check_value(self, value: str, item) -> str:
        value = strip_tags(value).strip()
        if not value:
            raise invalid("value", "Value required")
        if len(value) > (60 if self.statuses else 255):
            raise invalid("value", "Value is too long")
        column = "name__iexact" if self.statuses else "value__iexact"
        if self.rows().filter(**{column: value}).exclude(pk=item.pk if item else None).exists():
            raise invalid("value", "Value already in use")
        return value

    def save(self, item, data: dict):
        if item is None and self.list.masks & LOCK_ADD:
            raise Problem(403, "locked", "Items cannot be added to this list")
        value = self.check_value(data.get("value", self.shape(item)["value"]), item)
        properties = self.property_values(data.get("properties") or {})
        return (self.save_status if self.statuses else self.save_item)(item, value, properties, data)

    def save_item(self, item, value: str, properties: dict, data: dict):
        item = item or ListItem(list=self.list, status=ENABLED, sort=0, extra=None, properties=None)
        item.value, item.sort = value, data.get("sort", item.sort)
        if "abbreviation" in data and not self.list.masks & NO_ABBREV:
            item.extra = strip_tags(data["abbreviation"]).strip() or None
        if "enabled" in data:
            item.status = item.status | ENABLED if data["enabled"] else item.status & ~ENABLED
        if properties:
            item.properties = json.dumps(parse(item.properties) | properties)
        item.save()
        return item

    def save_status(self, item, value: str, properties: dict, data: dict):
        now = timezone.now()
        if item is None:
            item = TicketStatus(mode=ENABLED, flags=0, sort=0, state="open", properties="{}", created=now)
        internal = item.mode & INTERNAL
        if (state := data.get("state")) and state != item.state:
            if internal:
                raise invalid("state", "The state of a built-in status cannot change")
            item.state = state
        item.name, item.sort, item.updated = value, data.get("sort", item.sort), now
        if "enabled" in data:
            self.check_toggle(item, data["enabled"])
            item.mode = item.mode | ENABLED if data["enabled"] else item.mode & ~ENABLED
        props = status_properties(item, self.fields) | properties
        if "description" in data:
            props["description"] = strip_tags(data["description"]).strip()
        if item.state == "closed":
            if "allow_reopen" in data:
                props["allowreopen"] = data["allow_reopen"]
            if "reopen_status_id" in data:
                target = data["reopen_status_id"]
                if target and not TicketStatus.objects.filter(pk=target, state="open").exists():
                    raise invalid("reopen_status_id", "Choose an open status")
                props["reopenstatus"] = target
        item.properties = json.dumps(props)
        item.save()
        return item

    def check_toggle(self, item, on: bool) -> None:
        if not on and (item.mode & INTERNAL or item.pk == core("default_ticket_status_id")):
            raise invalid("enabled", "Built-in and default statuses stay enabled")

    def set_enabled(self, item_id: int, on: bool) -> None:
        item = self.find(item_id)
        column = "mode" if self.statuses else "status"
        if self.statuses:
            self.check_toggle(item, on)
        current = getattr(item, column)
        setattr(item, column, current | ENABLED if on else current & ~ENABLED)
        item.save(update_fields=[column])

    def delete(self, item_id: int) -> None:
        item = self.find(item_id)
        if not self.statuses:
            if item.status & INTERNAL:
                raise Problem(409, "locked", "This item cannot be deleted")
            item.list = None  # as PHP: tickets that chose the item keep it
            item.save(update_fields=["list"])
            return
        if item.mode & INTERNAL or item.pk == core("default_ticket_status_id"):
            raise Problem(409, "locked", "Built-in and default statuses cannot be deleted")
        if Ticket.objects.filter(status_id=item.pk).exists():
            raise Problem(409, "in-use", "Tickets have this status")
        item.delete()


def item_payload(items: Items, item) -> dict:
    options = {"state": choices(STATES.items())} if items.statuses else {}
    return {"values": items.shape(item), "options": options,
            "fields": [{"id": f.pk, "label": f.label, "name": f.name, "type": f.type} for f in items.custom()]}


def saved_item(items: Items, item, request) -> dict:
    data = validated(ItemInput, request)
    with transaction.atomic():
        item = items.save(item, data)
    return item_payload(items, items.find(item.pk))


class ListItems(AdminView):
    def get(self, request, pk: int):
        items = Items(pk)
        return Response({"results": [items.shape(i) for i in items.rows()],
                         "fields": [{"id": f.pk, "label": f.label} for f in items.custom()]})

    def post(self, request, pk: int):
        return Response(saved_item(Items(pk), None, request), status=status.HTTP_201_CREATED)


class ListItemForm(AdminView):
    def get(self, request, pk: int):
        return Response(item_payload(Items(pk), None))


class ListItemDetail(AdminView):
    def get(self, request, pk: int, item_id: int):
        items = Items(pk)
        return Response(item_payload(items, items.find(item_id)))

    def patch(self, request, pk: int, item_id: int):
        items = Items(pk)
        return Response(saved_item(items, items.find(item_id), request))


class ItemBulk(BulkInput):
    action = serializers.ChoiceField(choices=("enable", "disable", "delete"))


class SortInput(serializers.Serializer):
    order = serializers.ListField(child=serializers.IntegerField(), max_length=5000)


class ListItemsBulk(AdminView):
    def post(self, request, pk: int):
        items = Items(pk)
        data = validated(ItemBulk, request)
        action = data["action"]
        run = items.delete if action == "delete" else lambda i: items.set_enabled(i, action == "enable")
        return Response(each(data["ids"], run))


class ListItemsSort(AdminView):
    """The manual order: the item ids, first to last."""

    def post(self, request, pk: int):
        items = Items(pk)
        order = validated(SortInput, request)["order"]
        with transaction.atomic():
            for position, item_id in enumerate(order, start=1):
                items.rows().filter(pk=item_id).update(sort=position)
        return Response({"results": [items.shape(i) for i in items.rows()]})


class ImportInput(serializers.Serializer):
    csv = serializers.CharField(max_length=1_000_000, trim_whitespace=False)


class ListItemsImport(AdminView):
    """Pasted or uploaded CSV text: value, abbreviation, then the properties, or the same as a header row. A value
    already in the list is updated. Nothing is stored when a row is wrong."""

    @transaction.atomic
    def post(self, request, pk: int):
        items = Items(pk)
        rows = [r for r in csv.reader(io.StringIO(validated(ImportInput, request)["csv"].lstrip("\ufeff")))
                if any(cell.strip() for cell in r)]
        columns = ["value", "abbreviation"] if not items.statuses else ["value"]
        columns += [str(f.pk) for f in items.custom()]
        names = {"value": "value", "abbreviation": "abbreviation"}
        names |= {f.label.lower(): str(f.pk) for f in items.custom()}
        names |= {f.name.lower(): str(f.pk) for f in items.custom() if f.name}
        if rows and "value" in [c.strip().lower() for c in rows[0]]:
            header = [c.strip().lower() for c in rows.pop(0)]
            if unknown := [c for c in header if c not in names]:
                raise invalid("csv", f"Unknown column {unknown[0]}")
            columns = [names[c] for c in header]
        if not rows:
            raise invalid("csv", "Unable to parse submitted items")
        for number, row in enumerate(rows, start=1):
            cells = dict(zip(columns, (c.strip() for c in row), strict=False))
            data = {k: v for k, v in cells.items() if k in ("value", "abbreviation") and v}
            data["properties"] = {k: v for k, v in cells.items() if k not in ("value", "abbreviation") and v}
            column = "name__iexact" if items.statuses else "value__iexact"
            try:
                items.save(items.rows().filter(**{column: data.get("value", "")}).first(), data)
            except Problem as problem:
                raise invalid("csv", f"Row {number}: {problem.detail}") from None
        return Response({"imported": len(rows)})
