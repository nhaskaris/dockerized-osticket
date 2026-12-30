import base64
import fnmatch
import hashlib
import logging
import mimetypes
import time

from django.utils import timezone

from osticket.models import Attachment, Config, File, FileChunk

from . import plugins
from .i18n.current import say
from .problems import Problem

CHUNK_SIZE = 500 * 1024  # the same as osTicket's CHUNK_SIZE
ENTRY = "H"
log = logging.getLogger("api.files")


def _cfg(key: str, default: str = "") -> str:
    return Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first() or default


def max_size() -> int:
    return int(_cfg("max_file_size", "1048576") or 1048576)


def _url_safe(text: str) -> str:
    return text.replace("=", "").replace("+", "-").replace("/", "_")


def key_and_signature(data: bytes) -> tuple[str, str]:
    sha1 = hashlib.sha1(data, usedforsecurity=False).digest()  # noqa: S324 (osTicket's file naming, not security)
    md5 = hashlib.md5(data, usedforsecurity=False).digest()  # noqa: S324
    prefix = base64.b64encode(hashlib.sha1(str(time.time()).encode(), usedforsecurity=False).digest()).decode()
    key = (prefix[:5] + base64.b64encode(sha1).decode())
    sig = base64.b64encode(sha1).decode()[:16] + base64.b64encode(md5).decode()[:16]
    return _url_safe(key), _url_safe(sig)


# accepted when the site has no list of its own ("allowed_filetypes")
DEFAULT_TYPES = (
    ".pdf .doc .docx .xls .xlsx .ppt .pptx .odt .ods .odp .rtf .txt .log .csv .xml .json .conf .cfg "
    ".png .jpg .jpeg .gif .bmp .webp .tif .tiff .heic .mp3 .mp4 .mov .zip .rar .7z .gz .pcap .pcapng "
    ".eml .msg .ics .vcf .p7s .asc .sig .cer .crt .pem image/png image/jpeg image/gif message/rfc822"
).split()
# refused whatever the list says, also inside a name such as "invoice.php.pdf"
DANGEROUS = frozenset(
    "php php3 php4 php5 php7 php8 phtml phar asp aspx jsp cgi exe dll msi scr bat cmd ps1 vbs vbe js jse wsf wsh "
    "hta jar lnk reg sh apk html htm xhtml svg".split())

_ZIP, _OLE = (b"PK",), (b"\xd0\xcf\x11\xe0",)
_IMAGE = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"RIFF", b"II*\x00", b"MM\x00*")
# how a file of each kind begins; a picture under another picture's ending is common and harmless
SIGNATURES = {
    **dict.fromkeys("png jpg jpeg gif bmp webp tif tiff".split(), _IMAGE),
    **dict.fromkeys("docx xlsx pptx odt ods odp zip".split(), _ZIP + _OLE),  # OLE: a password protected document
    **dict.fromkeys("doc xls ppt msg".split(), _OLE + _ZIP + (b"{\\rtf", b"<?xml")),
    "rtf": (b"{\\rtf",), "rar": (b"Rar!",), "7z": (b"7z\xbc\xaf",), "gz": (b"\x1f\x8b",),
}
_MACH_O = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe")


def allowed_types() -> list[str]:
    listed = [p.strip().lower() for p in _cfg("allowed_filetypes").replace("\n", ",").split(",") if p.strip()]
    return listed or DEFAULT_TYPES


def allowed(name: str, mime: str) -> bool:
    """The admin's list of allowed types (".pdf, .doc, image/*"), after the endings that are never accepted."""
    name = name.lower().rstrip(". ")
    endings = [e.strip() for e in name.split(".")[1:]]
    # "com" is a program only at the end: elsewhere it is a domain name
    if "\u202e" in name or DANGEROUS.intersection(endings) or endings[-1:] == ["com"]:
        return False
    return any(fnmatch.fnmatch(name, f"*{p}") if p.startswith(".") else fnmatch.fnmatch(mime.lower(), p)
               for p in allowed_types())


def content_fits(name: str, data: bytes) -> bool:
    """False for a program under any name, and for a file that does not begin as its ending says."""
    if data.startswith((b"\x7fELF", *_MACH_O)) or (data.startswith(b"MZ") and b"\x00" in data[:64]):
        return False
    ending = name.lower().rstrip(". ").rpartition(".")[2]
    if ending == "pdf":
        return b"%PDF" in data[:1024]
    return ending not in SIGNATURES or data.startswith(SIGNATURES[ending])


def store(name: str, data: bytes, mime: str | None = None) -> File:
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()[:255]
    if not name:
        raise Problem(422, "invalid", "The file has no name")
    if not data:
        raise Problem(422, "invalid", say('%s is empty', name))
    if len(data) > max_size():
        raise Problem(413, "too-large", say('%s is too large (the limit is %s bytes)', name, max_size()))
    mime = (mime or mimetypes.guess_type(name)[0] or "application/octet-stream").lower()[:255]
    if not allowed(name, mime):
        raise Problem(422, "type-not-allowed", say('%s: this file type is not allowed', name))
    if not content_fits(name, data):
        raise Problem(422, "type-not-allowed", say('%s: the content does not match the file type', name))
    key, sig = key_and_signature(data)
    if existing := File.objects.filter(signature=sig, size=len(data)).first():
        existing.sent_as = name  # the same content under another name: the attachment keeps this one
        return existing
    file = File.objects.create(ft="T", bk="D", type=mime, size=len(data), key=key, signature=sig, name=name,
                               created=timezone.now())
    save_content(file, data)
    return file


def save_content(file: File, data: bytes) -> None:
    """To the storage plugin that takes new files, else (or when it fails) to the database as osTicket does."""
    if found := plugins.new_file_storage():
        code, store_, values = found
        try:
            attrs = store_.write(file.key, data, values) or None
        except Exception:  # noqa: BLE001 - an upload must not be lost because a storage is unreachable
            log.exception("Storage %s failed; %s is kept in the database", code, file.pk)
        else:
            File.objects.filter(pk=file.pk).update(bk=code, attrs=attrs)
            file.bk, file.attrs = code, attrs
            return
    for index in range(0, len(data), CHUNK_SIZE):
        FileChunk.objects.create(file=file, chunk_id=index // CHUNK_SIZE, filedata=data[index:index + CHUNK_SIZE])


def delete_content(file: File) -> bool:
    """Remove the bytes; False when the storage that has them cannot do it now."""
    if file.bk == "D":
        FileChunk.objects.filter(file=file).delete()
        return True
    if (found := plugins.storage_for(file.bk)) is None:
        return False
    try:
        found[0].delete(file.key, file.attrs or "", found[1])
    except Exception:  # noqa: BLE001
        log.exception("Storage %s could not delete file %s", file.bk, file.pk)
        return False
    return True


def token(file: File) -> str:
    return f"{file.pk}.{file.key}"


def by_tokens(tokens: list[str]) -> list[File]:
    files = []
    for item in tokens:
        ident, _, key = item.partition(".")
        file = File.objects.filter(pk=int(ident), key=key).first() if ident.isdigit() and key else None
        if file is None:
            raise Problem(422, "invalid", "Unknown upload")
        files.append(file)
    return files


INLINE_IMAGES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"}  # passive pictures; never SVG


def shown_in(body: str, files: list[File]) -> set[int]:
    """The ids of the pictures among `files` that the text shows as cid:<key>."""
    return {f.pk for f in files if f.type in INLINE_IMAGES and f"cid:{f.key}" in (body or "")}


def attach(entry_id: int, files: list[File], inline: frozenset[int] | set[int] = frozenset()) -> None:
    """Attach files to a thread entry; those whose id is in `inline` are pictures the entry's text shows (not listed as files)."""
    for file in dict.fromkeys(files):
        name = getattr(file, "sent_as", None)
        Attachment.objects.create(object_id=entry_id, type=ENTRY, file=file, name=name if name != file.name else None, inline=int(file.pk in inline), lang=None)


def content(file: File) -> bytes:
    if file.bk != "D":
        if (found := plugins.storage_for(file.bk)) is None:
            raise Problem(503, "storage-unavailable", "The plugin that keeps this file is not enabled")
        try:
            return found[0].read(file.key, file.attrs or "", found[1])
        except Exception as exc:  # noqa: BLE001
            log.exception("Storage %s could not read file %s", file.bk, file.pk)
            raise Problem(503, "storage-unavailable", "This file cannot be read right now") from exc
    return b"".join(bytes(c.filedata) for c in FileChunk.objects.filter(file=file).order_by("chunk_id"))
