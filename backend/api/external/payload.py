"""Reading a request the way osTicket's ApiJsonDataParser does; XML arrives here in the same shape (xmlformat.py)."""

import base64
import binascii
import re
from urllib.parse import unquote_to_bytes

from .. import files
from ..directory import invalid
from ..i18n.current import say
from ..problems import Problem

DATA_URI = re.compile(r"data:(?P<mime>[\w.+-]+/[\w.+-]+)?(?P<params>(;[\w-]+=[\w.-]+)*)(?P<base64>;base64)?,(?P<data>.*)", re.S)
MAX_FILES = 20


def body(request, allowed: set[str]) -> dict:
    limit = 2 * files.max_size() + 1024 * 1024
    if int(request.META.get("CONTENT_LENGTH") or 0) > limit:
        raise Problem(413, "too-large", "The request is too large")
    data = request.data
    if not isinstance(data, dict):
        raise Problem(400, "invalid", "A JSON object is required")
    if unknown := sorted(set(data) - allowed):
        raise Problem(400, "invalid", say("Unexpected field: %s", unknown[0]))
    return data


def _decode(data: str) -> bytes:
    try:
        return base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise invalid("attachments", "Poorly encoded base64 data") from None


def data_uri(value: str) -> tuple[str, bytes] | None:
    if not (found := DATA_URI.fullmatch(value)):
        return None
    data = _decode(found["data"]) if found["base64"] else unquote_to_bytes(found["data"])
    return found["mime"] or "text/plain", data


def message(value) -> tuple[str, str]:
    """(text, format): plain text, or a data: URI that says it is HTML."""
    text = value if isinstance(value, str) else ""
    if found := data_uri(text):
        return found[1].decode("utf-8", "replace"), "html" if found[0] == "text/html" else "text"
    return text, "text"


def attachments(sent) -> list[tuple[str, str, bytes]]:
    """(name, type, content) of each: {name, type, data, encoding} or osTicket's {"name.txt": "data:..."}."""
    if sent in (None, ""):
        return []
    if not isinstance(sent, list) or len(sent) > MAX_FILES:
        raise invalid("attachments", "Attachments must be a list")
    out = []
    for item in sent:
        if not isinstance(item, dict) or not item:
            raise invalid("attachments", "Attachments must be a list")
        if "name" not in item and len(item) == 1:
            name, value = next(iter(item.items()))
            found = data_uri(str(value))
            mime, content = found or ("text/plain", str(value).encode())
        else:
            name, mime = str(item.get("name") or ""), str(item.get("type") or "application/octet-stream")
            raw = str(item.get("data") or "")
            content = _decode(raw) if str(item.get("encoding") or "").lower() == "base64" else raw.encode()
        if not name or not content:
            raise invalid("attachments", "Attachment: invalid or empty data")
        if len(content) > files.max_size() or not files.allowed(name, mime):
            raise invalid("attachments", say("%s: this file is not allowed or too large", name))
        out.append((name[:255], mime[:255], content))
    return out
