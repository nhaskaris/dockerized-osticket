"""Uploaded files: the same rows osTicket writes (file, file_chunk with backend "D", attachment)."""

import base64
import fnmatch
import hashlib
import mimetypes
import time

from django.utils import timezone

from osticket.models import Attachment, Config, File, FileChunk

from .problems import Problem

CHUNK_SIZE = 500 * 1024  # the same as osTicket's CHUNK_SIZE
ENTRY = "H"  # attachment.type of a thread entry


def _cfg(key: str, default: str = "") -> str:
    return Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first() or default


def max_size() -> int:
    return int(_cfg("max_file_size", "1048576") or 1048576)


def _url_safe(text: str) -> str:
    return text.replace("=", "").replace("+", "-").replace("/", "_")


def key_and_signature(data: bytes) -> tuple[str, str]:
    """AttachmentFile::_getKeyAndHash(): a unique key for the content and a hash of it."""
    sha1 = hashlib.sha1(data, usedforsecurity=False).digest()  # noqa: S324 (osTicket's file naming, not security)
    md5 = hashlib.md5(data, usedforsecurity=False).digest()  # noqa: S324
    prefix = base64.b64encode(hashlib.sha1(str(time.time()).encode(), usedforsecurity=False).digest()).decode()
    key = (prefix[:5] + base64.b64encode(sha1).decode())
    sig = base64.b64encode(sha1).decode()[:16] + base64.b64encode(md5).decode()[:16]
    return _url_safe(key), _url_safe(sig)


def allowed(name: str, mime: str) -> bool:
    """The admin's list of allowed types (".pdf, .doc, image/*"); an empty list allows every file."""
    patterns = [p.strip().lower() for p in _cfg("allowed_filetypes").replace("\n", ",").split(",") if p.strip()]
    if not patterns:
        return True
    name = name.lower()
    return any(fnmatch.fnmatch(name, f"*{p}") if p.startswith(".") else fnmatch.fnmatch(mime.lower(), p) for p in patterns)


def store(name: str, data: bytes, mime: str | None = None) -> File:
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()[:255]
    if not name:
        raise Problem(422, "invalid", "The file has no name")
    if not data:
        raise Problem(422, "invalid", f"{name} is empty")
    if len(data) > max_size():
        raise Problem(413, "too-large", f"{name} is too large (the limit is {max_size()} bytes)")
    mime = (mime or mimetypes.guess_type(name)[0] or "application/octet-stream").lower()[:255]
    if not allowed(name, mime):
        raise Problem(422, "type-not-allowed", f"{name}: this file type is not allowed")
    key, sig = key_and_signature(data)
    if existing := File.objects.filter(signature=sig, size=len(data)).first():
        return existing
    file = File.objects.create(ft="T", bk="D", type=mime, size=len(data), key=key, signature=sig, name=name,
                               created=timezone.now())
    for index in range(0, len(data), CHUNK_SIZE):
        FileChunk.objects.create(file=file, chunk_id=index // CHUNK_SIZE, filedata=data[index:index + CHUNK_SIZE])
    return file


def token(file: File) -> str:
    return f"{file.pk}.{file.key}"


def by_tokens(tokens: list[str]) -> list[File]:
    """The files an upload handed out, by token ("id.key"); an unknown or altered token is refused."""
    files = []
    for item in tokens:
        ident, _, key = item.partition(".")
        file = File.objects.filter(pk=int(ident), key=key).first() if ident.isdigit() and key else None
        if file is None:
            raise Problem(422, "invalid", "Unknown upload")
        files.append(file)
    return files


def attach(entry_id: int, files: list[File]) -> None:
    for file in dict.fromkeys(files):
        Attachment.objects.create(object_id=entry_id, type=ENTRY, file=file, name=None, inline=0, lang=None)


def content(file: File) -> bytes:
    return b"".join(bytes(c.filedata) for c in FileChunk.objects.filter(file=file).order_by("chunk_id"))
