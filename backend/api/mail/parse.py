import re
from dataclasses import dataclass, field
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import getaddresses

from .. import richtext
from ..actions import plain_body

MAX_SIZE = 50 * 1024 * 1024


class ParseError(Exception):
    pass


@dataclass
class Attachment:
    name: str
    mime: str
    data: bytes
    cid: str = ""  # Content-ID without the angle brackets: what an <img src="cid:..."> in the body refers to


def _cid(part) -> str:
    return str(part.get("Content-ID") or "").strip().strip("<>").strip()


@dataclass
class Incoming:
    name: str = ""
    email: str = ""
    subject: str = ""
    mid: str = ""
    in_reply_to: str = ""
    references: str = ""
    reply_to: str = ""
    reply_to_name: str = ""
    body: str = ""
    html: bool = False
    recipients: list = field(default_factory=list)
    attachments: list = field(default_factory=list)
    headers: str = ""
    delivered_to: list = field(default_factory=list)
    marker: str = ""
    bounce: bool = False
    auto_reply: bool = False

    @property
    def addressee(self) -> str:
        return " ".join(f"{n} {a}".strip() for n, a in self.recipients)


def _first_address(value: str | None) -> tuple[str, str]:
    found = [(n, a) for n, a in getaddresses([value or ""]) if a]
    return found[0] if found else ("", "")


def _is_auto_reply(msg: EmailMessage) -> bool:
    if (submitted := str(msg.get("Auto-Submitted") or "").strip().lower()) and submitted != "no":
        return True
    if str(msg.get("Precedence") or "").strip().lower() in ("bulk", "auto_reply", "junk", "list"):
        return True
    return any(msg.get(h) for h in ("X-Autoreply", "X-Autorespond", "X-Auto-Response-Suppress"))


def _bounce_text(msg: EmailMessage) -> str | None:
    if msg.get_content_type() != "multipart/report" or msg.get_param("report-type") != "delivery-status":
        return None
    for part in msg.walk():
        if part.get_content_type() == "message/delivery-status":
            status = "\n".join(str(sub) for sub in part.iter_parts())
            action = re.search(r"^Action:\s*(\w+)", status, re.I | re.M)
            if action and action.group(1).lower() == "failed":
                text = msg.get_body(preferencelist=("plain",))
                return (text.get_content() if text else status).strip() or status
    return None


def _body(msg: EmailMessage) -> tuple[str, bool]:
    part = msg.get_body(preferencelist=("html", "plain"))
    if part is None:
        return "", False
    try:
        content = part.get_content()
    except (LookupError, UnicodeDecodeError):
        content = part.get_payload(decode=True).decode("utf-8", "replace") if part.get_payload() else ""
    if part.get_content_type() == "text/html":
        return richtext.clean(content), True
    return plain_body(content), False


MARKER = re.compile(r'(?:class="mid-|Ref-Mid: )([^"\s]*)(?:$|")', re.M)


def _marker(msg: EmailMessage) -> str:
    for part in msg.walk():
        if part.get_content_maintype() == "text" and not part.get_filename():
            try:
                found = MARKER.search(part.get_content())
            except (LookupError, UnicodeDecodeError):
                continue
            if found:
                return found.group(1)
    return ""


PRIORITY = re.compile(r"(?:priority|importance): (\w)", re.I)
URGENCY = {"H": 2, "U": 2, "1": 2, "2": 2, "N": 3, "3": 3, "4": 3, "L": 4, "5": 4, "6": 4}


def urgency_of(headers: str) -> int:
    """MailParse::parsePriority(): the priority urgency the first Priority / Importance header asks for, else 0."""
    found = PRIORITY.search(headers or "")
    return URGENCY.get(found.group(1).upper(), 0) if found else 0


def parse(raw: bytes) -> Incoming:
    if len(raw) > MAX_SIZE:
        raise ParseError("The message is too large")
    msg = message_from_bytes(raw, policy=policy.default)
    if not msg.keys():
        raise ParseError("The message has no headers")
    name, address = _first_address(msg.get("From"))
    reply_name, reply_address = _first_address(msg.get("Reply-To"))
    out = Incoming(
        name=name, email=address.lower(), subject=str(msg.get("Subject") or "").strip(),
        mid=str(msg.get("Message-ID") or "").strip(), in_reply_to=str(msg.get("In-Reply-To") or "").strip(),
        references=" ".join(str(msg.get("References") or "").split()), reply_to=reply_address.lower(), reply_to_name=reply_name,
        recipients=[(n, a.lower()) for n, a in getaddresses([str(v) for v in msg.get_all("To", []) + msg.get_all("Cc", [])]) if a],
        delivered_to=[a.lower() for _, a in getaddresses([str(v) for v in msg.get_all("Delivered-To", [])]) if a],
        headers="\n".join(f"{k}: {v}" for k, v in msg.items()), auto_reply=_is_auto_reply(msg))
    out.marker = _marker(msg)
    if (bounce := _bounce_text(msg)) is not None:
        out.bounce, out.body, out.html = True, plain_body(bounce), False
    else:
        out.body, out.html = _body(msg)
    for part in msg.iter_attachments():
        if part.get_content_type().startswith("multipart/") or part.is_multipart():
            continue
        data = part.get_payload(decode=True) or b""
        if data:
            out.attachments.append(Attachment(part.get_filename() or "attachment", part.get_content_type(), data, _cid(part)))
    for part in msg.walk():
        # pictures of an HTML body live inside multipart/related, which iter_attachments() takes for part of the body
        if part.get_content_maintype() != "image" or not (part.get_filename() or _cid(part)):
            continue
        if part.get_content_disposition() != "inline" and not _cid(part):
            continue
        data = part.get_payload(decode=True) or b""
        if data and not any(a.data == data for a in out.attachments):
            ext = part.get_content_subtype().split("+")[0].replace("jpeg", "jpg")
            out.attachments.append(Attachment(part.get_filename() or f"image-{len(out.attachments) + 1}.{ext}",
                                              part.get_content_type(), data, _cid(part)))
        elif data:
            for a in out.attachments:  # already listed as a plain attachment: remember its Content-ID
                if a.data == data and not a.cid:
                    a.cid = _cid(part)
    return out
