import logging

import bcrypt

log = logging.getLogger("api.auth")

# osTicket (phpass) stores agent passwords as bcrypt: $2a$ (or $2y$, $2b$) + two-digit cost.
SUPPORTED = (b"$2a$", b"$2y$", b"$2b$")
# a real hash of a random password, so that an unknown user costs the same time as a wrong password
DUMMY = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt(rounds=8))


def check_password(password: str, stored: str | None) -> bool:
    """True when `password` matches the osTicket hash. Never writes: hashes are not upgraded here.

    Older MD5 hashes (osTicket upgrades them at the next sign-in on the PHP side) and any other format are
    refused, which fails closed. bcrypt only reads 72 bytes, as PHP's crypt() does.
    """
    raw = (stored or "").encode()
    if not raw.startswith(SUPPORTED):
        bcrypt.checkpw(b"x", DUMMY)  # same cost as a real check
        if raw:
            log.warning("agent hash in an unsupported format (%s...)", raw[:4].decode(errors="replace"))
        return False
    try:
        return bcrypt.checkpw(password.encode()[:72], raw)
    except ValueError:
        return False


def waste_time() -> None:
    bcrypt.checkpw(b"x", DUMMY)
