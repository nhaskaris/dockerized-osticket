"""Agent passwords: reading what osTicket stored, and writing with Argon2id.

What the staff table holds
  - `$2a$08$...` bcrypt written by osTicket's PHP (also `$2y$`, `$2b$`): read here, upgraded on sign-in;
  - `$argon2id$v=19$m=...,t=...,p=...$salt$hash` written by this backend (Django's Argon2 hasher). It is stored
    without Django's own `argon2` prefix, as the plain standard string, because the PHP panel reads it with
    password_verify() (include/class.passwd.php) and that function only knows the standard form.
Anything else (old MD5, phpass `$P$`, empty) is refused, which fails closed.

With OST_ARGON2_PASSWORDS off (the default of the code, on in docker-compose.backend.yml) nothing is upgraded and a
changed password is written as bcrypt `$2y$`, which every PHP version can read. Turn it on only when the web
container runs the PHP that understands Argon2, and know that going back to an older web image then locks out the
agents who signed in here in the meantime.
"""

import logging
from dataclasses import dataclass
from functools import cache

import bcrypt
from argon2.exceptions import VerificationError
from django.conf import settings
from django.contrib.auth.hashers import get_hasher, make_password

log = logging.getLogger("api.auth")

BCRYPT = (b"$2a$", b"$2y$", b"$2b$")
ARGON2 = "$argon2"  # as stored: "$argon2id$v=19$..."; Django wants "argon2" in front of it
BCRYPT_COST_NEW = 12  # only used when Argon2 is switched off


@dataclass
class Verdict:
    ok: bool
    new_hash: str | None = None  # a stronger hash of the same password, when one should be stored


@cache
def _dummy_bcrypt() -> bytes:
    return bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt(rounds=8))


@cache
def _dummy_argon2() -> str:
    return make_password("not-a-real-password", hasher="argon2")


def _spend_bcrypt() -> None:
    bcrypt.checkpw(b"x", _dummy_bcrypt())


def _spend_argon2() -> None:
    get_hasher("argon2").verify("x", _dummy_argon2())


def hash_argon2(password: str) -> str:
    """The Argon2id hash in the form stored in the staff table (standard string, no Django prefix)."""
    return make_password(password, hasher="argon2").removeprefix("argon2")


def hash_new(password: str) -> str:
    """The hash for a password chosen now."""
    if settings.ARGON2_PASSWORDS:
        return hash_argon2(password)
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=BCRYPT_COST_NEW, prefix=b"2b")).replace(
        b"$2b$", b"$2y$").decode()


def verify(password: str, stored: str | None) -> Verdict:
    """Check a password. Both algorithms always cost one computation, so how long a sign-in takes says nothing
    about whether the account exists or which format it has. Never writes anything."""
    raw = stored or ""
    if raw.encode().startswith(BCRYPT):
        try:
            ok = bcrypt.checkpw(password.encode()[:72], raw.encode())  # bcrypt reads 72 bytes, as PHP's crypt()
        except ValueError:
            ok = False
        if ok and settings.ARGON2_PASSWORDS:
            return Verdict(True, hash_argon2(password))  # this was the Argon2 computation
        _spend_argon2()
        return Verdict(ok)
    if raw.startswith(ARGON2):
        _spend_bcrypt()
        hasher = get_hasher("argon2")
        encoded = "argon2" + raw
        try:
            ok = hasher.verify(password, encoded)
            stale = ok and settings.ARGON2_PASSWORDS and hasher.must_update(encoded)
        except (VerificationError, ValueError):
            return Verdict(False)
        return Verdict(ok, hash_argon2(password) if stale else None)
    _spend_bcrypt()
    _spend_argon2()
    if raw:
        log.warning("agent hash in an unsupported format (%s...)", raw[:4])
    return Verdict(False)
