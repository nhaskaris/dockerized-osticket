"""Custom "File Upload" fields (FileUploadField). The answer is {"<file id>": "name"} and each file is an attachment of type
"E" owned by crc32("E" + field id + entry id), so the PHP panel reads what is stored here and the other way round."""

import json
import zlib
from urllib.parse import quote

from django.http import HttpResponse

from osticket.models import Attachment, File, FormEntry, FormEntryValue, FormField

from . import files
from .i18n.current import say
from .problems import Problem

TYPE = "E"
# include/config/filetype.yaml
GROUPS = {
    "image": "bmp eps gif ico jpeg jpg png psd svg tiff", "audio": "m4a m4p m4r mid midi mp3 ogg wav",
    "text": "css htm html js json txt xml",
    "office": "accdb ai csv doc docm docx dwg dxf keynote mdb numbers pages pdf ppsm ppsx ppt pptm pptx rtf tex xls xlsb "
              "xlsm xlsx",
    "video": "avi dvi mp4 mpeg mpg ogg swf", "archive": "7z gz rar tar z zip",
}


def invalid(field: FormField, message: str) -> Problem:
    return Problem(422, "invalid", message, errors={str(field.pk): [message]})


def rules(field: FormField) -> dict:
    try:
        config = json.loads(field.configuration or "{}") or {}
    except ValueError:
        config = {}
    typed = [p.lower() for p in str(config.get("extensions") or "").replace(",", " ").split()]
    mimes = [p for p in typed if "/" in p]
    extensions = [] if ".*" in typed else ["." + p.lstrip(".") for p in typed if "/" not in p]
    chosen = config.get("mimetypes") if isinstance(config.get("mimetypes"), dict) else {}
    extensions += [f".{e}" for group in chosen for e in GROUPS.get(group, "").split()]
    return {"extensions": sorted(set(extensions)), "mimes": mimes,
            "size": int(config.get("size") or 0) or files.max_size(), "max": int(config.get("max") or 0)}


def check(field: FormField, name: str, size: int, mime: str) -> None:
    rule = rules(field)
    if size > rule["size"]:
        raise Problem(413, "too-large", say('%s is too large (the limit is %s bytes)', name, rule['size']))
    if not (rule["extensions"] or rule["mimes"]):
        return
    if (mime or "").lower() in rule["mimes"] or any(name.lower().endswith(e) for e in rule["extensions"]):
        return
    raise Problem(422, "type-not-allowed", say('%s: this file type is not allowed', name))


def listed(value: str | None) -> list[dict]:
    try:
        found = json.loads(value or "{}")
        return [{"id": int(k), "name": str(v)} for k, v in found.items()]
    except (ValueError, AttributeError):
        return []


def choose(field: FormField, items, current: str | None = None, *, tokens: bool = True) -> list[File]:
    """What the field is to hold. An item is a stored File, the id of a file it holds already, or (with `tokens`) an upload."""
    held = {str(f["id"]) for f in listed(current)}
    out = []
    for item in [] if items in (None, "") else items if isinstance(items, list) else [items]:
        if isinstance(item, File):
            found = item
        elif str(item) in held:
            out.append(File.objects.get(pk=int(item)))
            continue
        elif tokens and isinstance(item, str):
            found = files.by_tokens([item])[0]
        else:
            raise invalid(field, say('%s: unknown upload', field.label))
        if str(found.pk) not in held:
            check(field, found.name, found.size, found.type)
        out.append(found)
    out = list(dict.fromkeys(out))
    if (limit := rules(field)["max"]) and len(out) > limit:
        raise invalid(field, say('%s: at most %s files', field.label, limit))
    return out


def owner(field_id: int, entry_id: int) -> int:
    return zlib.crc32(f"E{field_id}{entry_id}".encode())


def _shared(field_id: int, entry_id: int) -> set[int]:
    """File ids other answers with the same owner number hold: field 1 of entry 23 and field 12 of entry 3 both give "E123"."""
    digits, held = f"{field_id}{entry_id}", set()
    for cut in range(1, len(digits)):
        other_field, other_entry = digits[:cut], digits[cut:]
        if other_entry.startswith("0") or (int(other_field), int(other_entry)) == (field_id, entry_id):
            continue
        for value in FormEntryValue.objects.filter(field_id=int(other_field), entry_id=int(other_entry)).values_list("value", flat=True):
            held |= {f["id"] for f in listed(value)}
    return held


def write(entry: FormEntry, field: FormField, chosen: list[File]) -> str:
    """Store the answer and its attachments; returns the stored value."""
    rows = FormEntryValue.objects.filter(entry=entry, field=field)
    before = {f["id"] for f in listed(rows.values_list("value", flat=True).first())}
    value = json.dumps({str(f.pk): f.name for f in chosen}, separators=(",", ":")) if chosen else ""
    if rows.exists():
        rows.update(value=value, value_id=None)
    else:
        FormEntryValue.objects.create(entry=entry, field=field, value=value, value_id=None)
    key, keep = owner(field.pk, entry.pk), {f.pk for f in chosen}
    attached = Attachment.objects.filter(type=TYPE, object_id=key)
    if dropped := before - keep - _shared(field.pk, entry.pk):
        attached.filter(file_id__in=dropped).delete()
    have = set(attached.values_list("file_id", flat=True))
    for file in chosen:
        if file.pk not in have:
            Attachment.objects.create(object_id=key, type=TYPE, file=file, name=None, inline=0, lang=None)
    return value


def delete(entries) -> None:
    for entry in entries:
        for field_id in FormEntryValue.objects.filter(entry=entry, field__type="files").values_list("field_id", flat=True):
            ids = {f["id"] for f in listed(FormEntryValue.objects.get(entry=entry, field_id=field_id).value)}
            Attachment.objects.filter(type=TYPE, object_id=owner(field_id, entry.pk),
                                      file_id__in=ids - _shared(field_id, entry.pk)).delete()


def with_urls(info: dict, base: str) -> dict:
    """Give the files of a field's description their download addresses under `base`."""
    if info["kind"] == "files":
        info["value"] = [f | {"url": f"{base}/fields/{info['key']}/files/{f['id']}"} for f in info["value"]]
    return info


def download(entry: FormEntry, field: FormField, file_id: int) -> HttpResponse:
    value = FormEntryValue.objects.filter(entry=entry, field=field).values_list("value", flat=True).first()
    found = next((f for f in listed(value) if f["id"] == file_id), None)
    att = found and Attachment.objects.filter(type=TYPE, object_id=owner(field.pk, entry.pk),
                                              file_id=file_id).select_related("file").first()
    if not att:
        raise Problem(404, "not-found", "No such attachment")
    response = HttpResponse(files.content(att.file), content_type=att.file.type or "application/octet-stream")
    response["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(found["name"])
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox"
    return response
