"""What users and organisations share: staff permissions, custom-form answers, the `__cdata` copies and quick notes."""

import json

from django.db import DatabaseError, transaction
from django.utils import timezone

from osticket.models import FormEntry, FormEntryValue, FormField, Note, Ticket

from . import content_i18n, field_files, fields, richtext
from .exports import stamp
from .fields import AGENT_EDIT, AGENT_REQUIRED, AGENT_VIEW, EXT_STORED
from .i18n.current import say
from .problems import Problem
from .visibility import visible_tickets

TICKET_LIMIT = 200


def has_perm(staff, key: str) -> bool:
    """Staff::hasPerm() for the staff-wide permissions; PHP gives administrators no bypass here."""
    try:
        return bool(json.loads(staff.permissions or "{}").get(key))
    except (ValueError, AttributeError):
        return False


def require(staff, key: str) -> None:
    if not has_perm(staff, key):
        raise Problem(403, "forbidden", "Action denied. Contact admin for access")


def invalid(field: str, message: str) -> Problem:
    return Problem(422, "invalid", message, errors={field: [message]})


def form_fields(form_id: int) -> list[FormField]:
    return list(FormField.objects.filter(form=form_id).order_by("sort", "pk"))


def editable(field: FormField) -> bool:
    flags = field.flags or 0
    known = field.type in fields.KINDS or field.type == "files"
    return bool(flags & AGENT_VIEW and flags & AGENT_EDIT) and known and field.type not in ("thread", "file")


def store_files(entry: FormEntry, field: FormField, value) -> bool:
    """Save an upload field: `value` lists the ids of the files to keep and the tokens of new uploads."""
    old = FormEntryValue.objects.filter(entry=entry, field=field).values_list("value", flat=True).first()
    chosen = field_files.choose(field, value, old)
    if (field.flags or 0) & AGENT_REQUIRED and not chosen:
        raise invalid(str(field.pk), say('%s is required', content_i18n.phrase('field.label', field.pk, field.label)))
    if old is not None and {f["id"] for f in field_files.listed(old)} == {f.pk for f in chosen}:
        return False
    field_files.write(entry, field, chosen)
    return True


def blank_info(field: FormField) -> dict:
    return fields._custom(field, None, True)


def entries(object_type: str, object_id: int, form_type: str):
    """The record's own form and the custom ("G") ones added to it."""
    qs = FormEntry.objects.filter(object_type=object_type, object_id=object_id, form__type__in=(form_type, "G"))
    return list(qs.select_related("form").order_by("sort", "pk"))


PATHS = {"U": "users", "O": "organizations"}


def groups(object_type: str, object_id: int, form_type: str, own: dict[str, str], may_edit: bool) -> list[dict]:
    """The custom forms of a user or organisation; `own` holds the values that live on the row itself."""
    out = []
    for entry in entries(object_type, object_id, form_type):
        values = {v.field_id: v for v in FormEntryValue.objects.filter(entry=entry)}
        listed = []
        for field in form_fields(entry.form_id):
            if not (field.flags or 0) & AGENT_VIEW or field.type in ("thread", "file"):
                continue
            info = fields._custom(field, values.get(field.pk), may_edit)
            field_files.with_urls(info, f"/api/v1/{PATHS[object_type]}/{object_id}")
            info["name"] = field.name
            if field.name in own:
                info["value"] = info["display"] = own[field.name]
                info["editable"] = may_edit and editable(field)
            listed.append(info)
        if listed:
            out.append({"title": content_i18n.form_title(entry.form), "fields": listed})
    return out


def read_values(form_id: int, given: dict, *, partial: bool) -> dict[FormField, tuple[str, int | None]]:
    """Submitted {fieldId or name: value} as stored values. Fields the row itself keeps (name, e-mail) are left to the
    caller; with `partial`, fields that were not submitted are left alone."""
    known = {}
    for field in form_fields(form_id):
        known[str(field.pk)] = field
        if field.name:
            known[field.name] = field
    out: dict[FormField, tuple[str, int | None]] = {}
    for key, value in given.items():
        field = known.get(str(key))
        if field is None or not editable(field) or (field.flags or 0) & EXT_STORED:
            raise invalid(str(key), "No such field")
        out[field] = (value, None) if field.type == "files" else fields.convert(field, value)
    if not partial:
        for field in form_fields(form_id):
            flags = field.flags or 0
            if flags & AGENT_REQUIRED and not flags & EXT_STORED and editable(field) and field not in out:
                raise invalid(str(field.pk), say('%s is required', content_i18n.phrase('field.label', field.pk, field.label)))
    return out


def add_entry(form_id: int, object_type: str, object_id: int, values: dict) -> None:
    now = timezone.now()
    entry = FormEntry.objects.create(form_id=form_id, object_id=object_id, object_type=object_type, sort=1,
                                     created=now, updated=now)
    for field in form_fields(form_id):
        if (field.flags or 0) & EXT_STORED or field.type in ("thread", "file"):
            continue
        if field.type == "files" and editable(field):
            store_files(entry, field, values.get(field, (None, None))[0])
            continue
        text, value_id = values.get(field, (None, None))
        FormEntryValue.objects.create(entry=entry, field=field, value=text, value_id=value_id)


def save_values(object_type: str, object_id: int, form_id: int, values: dict) -> bool:
    if not values:
        return False
    entry = FormEntry.objects.filter(object_type=object_type, object_id=object_id, form_id=form_id).order_by("pk").first()
    if entry is None:
        add_entry(form_id, object_type, object_id, values)
        return True
    changed = False
    for field, (text, value_id) in values.items():
        if field.type == "files":
            changed = store_files(entry, field, text) or changed
            continue
        rows = FormEntryValue.objects.filter(entry=entry, field=field)
        current = rows.first()
        if current is None:
            FormEntryValue.objects.create(entry=entry, field=field, value=text, value_id=value_id)
            changed = True
        elif (current.value or "") != text:
            rows.update(value=text, value_id=value_id)
            changed = True
    if changed:
        entry.updated = timezone.now()
        entry.save()
    return changed


def save_added(object_type: str, object_id: int, given: dict) -> tuple[dict, bool]:
    """Save the submitted values that belong to added forms; returns the rest (the record's own form) and whether
    anything changed."""
    rest, changed = dict(given), False
    for entry in FormEntry.objects.filter(object_type=object_type, object_id=object_id, form__type="G"):
        keys = {str(f.pk) for f in form_fields(entry.form_id)}
        mine = {k: rest.pop(k) for k in list(rest) if str(k) in keys}
        if mine:
            changed = save_values(object_type, object_id, entry.form_id, read_values(entry.form_id, mine, partial=True)) or changed
    return rest, changed


def delete_entries(object_type: str, object_id: int) -> None:
    found = FormEntry.objects.filter(object_type=object_type, object_id=object_id)
    field_files.delete(found)
    ids = list(found.values_list("pk", flat=True))
    FormEntryValue.objects.filter(entry_id__in=ids).delete()
    FormEntry.objects.filter(pk__in=ids).delete()


def sync_cdata(model, key: str, object_id: int, values: dict | None) -> None:
    """The flattened copy osTicket searches and sorts by. PHP creates the table on first use, so it may not exist yet."""
    try:
        with transaction.atomic():
            if values is None:
                model.objects.filter(**{key: object_id}).delete()
            elif values:
                model.objects.update_or_create(**{key: object_id}, defaults=values)
    except DatabaseError:
        pass


def cdata_of(model, values: dict) -> dict:
    columns = {f.name for f in model._meta.concrete_fields}
    return {field.name: text for field, (text, _) in values.items() if field.name in columns and field.type != "files"}


def tickets_of(staff, **filters) -> list[dict]:
    """The newest tickets of a user or organisation, limited to those this agent may see."""
    ids = Ticket.objects.filter(visible_tickets(staff), **filters).values_list("pk", flat=True)
    rows = (Ticket.objects.filter(pk__in=ids).select_related("status", "dept", "user", "cdata")
            .order_by("-created", "-pk")[:TICKET_LIMIT])
    out = []
    for t in rows:
        cdata = getattr(t, "cdata", None)
        out.append({"id": t.pk, "number": t.number, "subject": (cdata.subject if cdata else "") or "",
                    "status": content_i18n.status_name(t.status) if t.status else "", "state": t.status.state if t.status else "",
                    "department": content_i18n.dept_name(t.dept) if t.dept else "", "user": t.user.name if t.user else "",
                    "created": stamp(t.created, staff), "updated": stamp(t.lastupdate or t.updated, staff)})
    return out


def notes_of(staff, ext_id: str) -> list[dict]:
    rows = Note.objects.filter(ext_id=ext_id).select_related("staff").order_by("-created", "-pk")
    return [{"id": n.pk, "poster": " ".join(filter(None, [n.staff.firstname, n.staff.lastname])) if n.staff else "",
             "body": richtext.clean(n.body or ""), "created": stamp(n.created, staff)} for n in rows]


def add_note(staff, ext_id: str, text: str) -> None:
    body = richtext.clean(text.strip())
    if richtext.is_blank(body):
        raise invalid("note", "Write a note first")
    now = timezone.now()
    Note.objects.create(staff=staff, ext_id=ext_id, body=body, status=0, sort=0, created=now, updated=now)
