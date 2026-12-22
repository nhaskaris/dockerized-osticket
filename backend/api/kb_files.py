"""Attachments, inline pictures and translations of knowledge base articles, categories and canned responses."""

import hashlib
import re

from django.http import HttpResponse
from django.utils import timezone

from osticket.models import Attachment, Config, Translation

from . import files, richtext
from .exports import download
from .problems import Problem

FAQ, CANNED = "F", "C"
MAX_FILES = 20
CID = re.compile(r"""\bcid:([\w.-]+)""", re.I)
COMPLEX = 0x08  # CustomDataTranslation::FLAG_COMPLEX


def attachments(kind: str, object_id: int, *, inline: bool = False):
    return (Attachment.objects.filter(type=kind, object_id=object_id, inline=int(inline))
            .select_related("file").order_by("pk"))


def listed(kind: str, object_id: int, base: str) -> list[dict]:
    return [{"id": a.pk, "file": a.file_id, "name": a.name or a.file.name, "size": a.file.size,
             "url": f"{base}/attachments/{a.pk}"} for a in attachments(kind, object_id)]


def serve(kind: str, object_id: int, attachment_id: int) -> HttpResponse:
    att = Attachment.objects.filter(pk=attachment_id, type=kind, object_id=object_id).select_related("file").first()
    if att is None:
        raise Problem(404, "not-found", "No such attachment")
    mime = att.file.type or "application/octet-stream"
    response = download(att.name or att.file.name, mime, files.content(att.file))
    if att.inline and mime in files.INLINE_IMAGES:
        response["Content-Disposition"] = "inline"
    response["Content-Security-Policy"] = "sandbox"
    return response


def viewable(html: str, kind: str, object_id: int, base: str) -> str:
    """Stored text shows its pictures as cid:<file key>; point them at the attachment download."""
    urls = {a.file.key: f"{base}/attachments/{a.pk}" for a in attachments(kind, object_id, inline=True)}
    return CID.sub(lambda m: urls.get(m.group(1), m.group(0)), richtext.clean(html or ""))


def stored(html: str, kind: str, object_id: int, base: str) -> str:
    """The reverse of viewable(), for text coming back from the editor."""
    html = richtext.clean(html)
    for att in attachments(kind, object_id, inline=True):
        html = html.replace(f"{base}/attachments/{att.pk}\"", f"cid:{att.file.key}\"")
    return html


def save(kind: str, object_id: int, texts: list[str], new_tokens: list[str], keep: list[int] | None) -> None:
    """Pictures the texts refer to become inline attachments, the other uploads listed ones; `keep` names the files
    that stay (None: all of them)."""
    used = {key for text in texts for key in CID.findall(text or "")}
    if keep is not None:
        attachments(kind, object_id).exclude(file_id__in=keep).delete()
    attachments(kind, object_id, inline=True).exclude(file__key__in=used).delete()
    have = set(Attachment.objects.filter(type=kind, object_id=object_id).values_list("file_id", flat=True))
    if len(new_tokens) > MAX_FILES:
        raise Problem(422, "invalid", f"At most {MAX_FILES} files at a time")
    for file in dict.fromkeys(files.by_tokens(new_tokens)):
        if file.pk not in have:
            picture = file.key in used and file.type in files.INLINE_IMAGES
            Attachment.objects.create(object_id=object_id, type=kind, file=file, name=None, inline=int(picture), lang=None)


def delete(kind: str, object_id: int) -> None:
    Attachment.objects.filter(type=kind, object_id=object_id).delete()


# ---- translations --------------------------------------------------------------------------------------------

def _config(key: str) -> str:
    return Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first() or ""


def languages() -> dict:
    """The languages the knowledge base can be translated into, besides the main one."""
    primary = _config("system_language") or "en_US"
    others = [c.strip() for c in _config("secondary_langs").split(",") if c.strip()]
    return {"primary": primary, "others": [c for c in others if c.lower() != primary.lower()]}


def decode(text: str) -> dict:
    blocks = (text or "").split("\x03")
    return dict(zip(blocks[1::2], blocks[2::2], strict=False)) if blocks[0] == "A" else {}


def encode(data: dict) -> str:
    return "A" + "".join(f"\x03{k}\x03{v}" for k, v in data.items())


def tag(subject: str, object_id: int) -> str:
    """_H(): the last 16 characters of the md5 of "faq.q:a.<id>" or "category.c:d.<id>"."""
    return hashlib.md5(f"{subject}.{object_id}".encode(), usedforsecurity=False).hexdigest()[-16:]


def translations(tag_: str) -> dict[str, dict]:
    return {t.lang: decode(t.text) for t in Translation.objects.filter(type="article", object_hash=tag_)}


def localized(tag_: str, lang: str, fallback: dict) -> dict:
    found = next((data for code, data in translations(tag_).items() if code.lower() == (lang or "").lower()), {})
    return {key: found.get(key) or value for key, value in fallback.items()}


def save_translations(tag_: str, sent: dict, fields: tuple[str, str], staff) -> None:
    """Only the configured languages; an entry with nothing in it is left as it was."""
    configured = languages()["others"]
    for lang, texts in sent.items():
        if lang not in configured or not isinstance(texts, dict):
            raise Problem(422, "invalid", f"{lang} is not a language of the knowledge base")
        title, body = fields
        data = {title: str(texts.get(title) or "").strip(), body: richtext.clean(str(texts.get(body) or ""))}
        if not any(data.values()):
            continue
        row = Translation.objects.filter(type="article", object_hash=tag_, lang=lang).first()
        if row is None:
            row = Translation(type="article", object_hash=tag_, lang=lang, revision=1, flags=0)
        elif decode(row.text) == data:
            continue
        row.text, row.flags = encode(data), (row.flags or 0) | COMPLEX
        row.agent_id, row.updated = staff.pk, timezone.now()
        row.save()
