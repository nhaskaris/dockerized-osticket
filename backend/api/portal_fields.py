"""The contact form as the end user sees it: which fields show, which may be changed, which are required."""

import json

from osticket.models import FormField

from . import content_i18n, directory, field_files, fields, files
from .directory import invalid
from .fields import CLIENT_EDIT, CLIENT_REQUIRED, CLIENT_VIEW, ENABLED, EXT_STORED
from .i18n.current import say

OWN = ("name", "email")
# not inputs; the last two are left by the PHP captcha plugins (the captcha here is not a form field)
HIDDEN = ("thread", "file", "turnstile", "recaptcha")


def _with_time(field: FormField) -> bool:
    try:
        return field.type == "datetime" and bool(json.loads(field.configuration or "{}").get("time"))
    except (ValueError, AttributeError):
        return False


def shown(form_id: int) -> list[FormField]:
    return [f for f in directory.form_fields(form_id)
            if (f.flags or 0) & ENABLED and f.flags & CLIENT_VIEW and f.type not in HIDDEN]


def required(field: FormField) -> bool:
    return bool((field.flags or 0) & CLIENT_REQUIRED) or field.name in OWN


def info(field: FormField, value=None) -> dict:
    out = fields._custom(field, value, True)
    out.update(name=field.name, required=required(field), hint=content_i18n.phrase("field.hint", field.pk, field.hint or ""), time=_with_time(field),
               editable=bool(field.flags & CLIENT_EDIT) and (field.type in fields.KINDS or field.type == "files"))
    return out


def store_parts(request, field: FormField) -> list:
    """The files sent for one upload field, checked against its rules before they are stored."""
    sent = request.FILES.getlist(f"field-{field.pk}")
    if not (field.flags or 0) & CLIENT_EDIT:
        return []
    if len(sent) > 20:
        raise invalid(str(field.pk), "Send at most 20 files")
    for upload in sent:
        field_files.check(field, upload.name, upload.size, upload.content_type or "")
    return [files.store(u.name, u.read(), u.content_type) for u in sent]


def read(form_id: int, given: dict, *, partial: bool) -> dict[FormField, tuple[str, int | None]]:
    """Submitted {name or id: value} for the fields kept as form answers (name and e-mail live on the user)."""
    editable = {f: f for f in shown(form_id)
                if f.flags & CLIENT_EDIT and f.type in fields.KINDS and not f.flags & EXT_STORED and f.name not in OWN}
    known = {str(f.pk): f for f in editable} | {f.name: f for f in editable if f.name}
    out = {}
    for key, value in given.items():
        field = known.get(str(key))
        if field is None:
            raise invalid(str(key), "No such field")
        if value in ("", None):
            out[field] = ("", None)
            continue
        out[field] = fields.convert(field, value)
    for field in editable:
        absent = not partial if field not in out else not out[field][0]
        if required(field) and absent:
            raise invalid(str(field.pk), say('%s is required', content_i18n.phrase('field.label', field.pk, field.label)))
    return out
