"""Message-IDs and ticket links the way osTicket builds them, so its mail fetcher and the client portal accept them.

Mailer::getMessageId() version "C", Mailer::getSystemMessageIdCode(), TicketAccessToken::issue() and Base32.
"""

import base64
import hashlib
import hmac
import secrets as py_secrets
import struct
import time

from .secrets import secret_salt

RAND_CHARS = "abcdefghiklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_="
BASE32 = "abcdefghijklmnopqrstuvwxyz012345"


def system_code(salt: str | None = None) -> str:
    salt = secret_salt() if salt is None else salt
    return base64.b64encode(hashlib.md5(b"mail" + salt.encode(), usedforsecurity=False).digest()).decode().replace("+", "=")[:6]


def message_id(from_email: str, *, utype: str, user_id: int, entry_id: int, thread_id: int,
               salt: str | None = None, rand: str | None = None) -> str:
    salt = secret_salt() if salt is None else salt
    rand = rand or "".join(py_secrets.choice(RAND_CHARS) for _ in range(5))
    sysid = system_code(salt)
    tag = struct.pack("<III", user_id, entry_id, thread_id) + utype.encode()[:1]
    mac = hmac.new(salt.encode(), b"C" + tag + rand.encode() + sysid.encode(), hashlib.sha256).digest()[:16]
    token = base64.b64encode(tag + mac).decode().rstrip("=")
    domain = from_email.split("@", 1)[1] if "@" in from_email else "osTicketMailer"
    return f"C{sysid}-{rand}-{token}@{domain}"


def decode(mid: str, salt: str | None = None) -> dict | None:
    """Mailer::decodeMessageId() for version "C": the ids packed into a message-id this help desk sent, or None."""
    salt = secret_salt() if salt is None else salt
    parts = mid.strip("<> ").split("@", 1)[0].split("-", 2)
    if len(parts) != 3 or not parts[0].startswith("C") or parts[0][1:] != system_code(salt):
        return None
    sysid, rand, token = parts[0][1:], parts[1], parts[2]
    try:
        raw = base64.b64decode(token + "=" * (-len(token) % 4), validate=True)
    except ValueError:
        return None
    if len(raw) != 29:
        return None
    tag, mac = raw[:13], raw[13:]
    wanted = hmac.new(salt.encode(), b"C" + tag + rand.encode() + sysid.encode(), hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(mac, wanted):
        return None
    user_id, entry_id, thread_id = struct.unpack("<III", tag[:12])
    return {"user_id": user_id, "entry_id": entry_id, "thread_id": thread_id, "user_class": tag[12:13].decode("latin-1")}


def base32(data: bytes) -> str:
    bits = "".join(f"{b:08b}" for b in data)
    bits += "0" * (-len(bits) % 5)
    return "".join(BASE32[int(bits[i:i + 5], 2)] for i in range(0, len(bits), 5))


def access_token(*, owner: bool, user_id: int, ticket_id: int, ticket_created: str,
                 salt: str | None = None, issued_at: int | None = None) -> str:
    """TicketAccessToken::issue(): `ticket_created` is the ticket's created column as the PHP prints it (Y-m-d H:i:s)."""
    salt = secret_salt() if salt is None else salt
    issued_at = int(time.time()) if issued_at is None else issued_at
    prefix = f"{'o' if owner else 'c'}2x{base32(struct.pack('<II', user_id, ticket_id))}{issued_at:08x}"
    mac = hmac.new(salt.encode(), f"{prefix}|{ticket_created}".encode(), hashlib.sha256).hexdigest()
    return prefix + mac
