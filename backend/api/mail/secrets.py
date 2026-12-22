"""osTicket's secret salt and the way it encrypts the SMTP passwords (include/class.crypto.php, CryptoOpenSSL).

The salt lives in ost-config.php, which this service reads (never writes) from a read-only mount; `OST_SECRET_SALT`
overrides it. A stored password looks like `$<algo>$<base64 of "$1$" + iv + AES-128-CBC ciphertext>`; the key is the
first 16 bytes of HMAC-SHA512(key=iv, message=salt + md5hex(subkey)).
"""

import base64
import hashlib
import hmac
import os
import re
from functools import lru_cache
from pathlib import Path

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from django.conf import settings

SALT_RE = re.compile(r"""define\(\s*['"]SECRET_SALT['"]\s*,\s*'((?:[^'\\]|\\.)*)'\s*\)""")


class SecretMissing(Exception):
    pass


@lru_cache(maxsize=1)
def secret_salt() -> str:
    if settings.OST_SECRET_SALT:
        return settings.OST_SECRET_SALT
    try:
        text = Path(settings.OST_CONFIG_FILE).read_text(encoding="utf-8")
    except OSError as exc:
        raise SecretMissing(f"cannot read {settings.OST_CONFIG_FILE}") from exc
    if not (found := SALT_RE.search(text)):
        raise SecretMissing("SECRET_SALT not found in the osTicket config file")
    return found.group(1).replace("\\'", "'").replace("\\\\", "\\")


def _key(salt: str, subkey: str, iv: bytes) -> bytes:
    message = (salt + hashlib.md5(subkey.encode(), usedforsecurity=False).hexdigest()).encode()
    return hmac.new(iv, message, hashlib.sha512).digest()[:16]


def decrypt(stored: str, subkey: str, salt: str | None = None) -> str | None:
    try:
        if not stored or stored[0] != "$":
            return None
        _, _tag, payload = stored.split("$", 2)
        inner = base64.b64decode(payload)
        _, _cid, rest = inner.split(b"$", 2)
        iv, ciphertext = rest[:16], rest[16:]
        key = _key(salt if salt is not None else secret_salt(), subkey, iv)
        decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        padded = decryptor.update(ciphertext) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        return (unpadder.update(padded) + unpadder.finalize()).decode()
    except (ValueError, UnicodeDecodeError):
        return None


def encrypt(plain: str, subkey: str, salt: str | None = None) -> str:
    """As Crypto::encrypt: tag 2 is the OpenSSL cipher class, "$1$" its AES-128-CBC."""
    iv = os.urandom(16)
    padder = padding.PKCS7(128).padder()
    encryptor = Cipher(algorithms.AES(_key(salt if salt is not None else secret_salt(), subkey, iv)), modes.CBC(iv)).encryptor()
    ciphertext = encryptor.update(padder.update(plain.encode()) + padder.finalize()) + encryptor.finalize()
    return "$2$" + base64.b64encode(b"$1$" + iv + ciphertext).decode()
