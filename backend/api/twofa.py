"""Second step of the sign-in: osTicket's two-factor backends.

  2fa-email   a six-digit code mailed to the agent (core), valid 6 minutes
  auth.agent  the Authenticator-app code (plugin auth-2fa): TOTP, SHA-1, 6 digits, 30 s, one step either side

An agent's choice is the `default_2fa` row of config namespace `staff.<id>`; the backend's own settings (the TOTP secret)
are in the row named after the backend. After the password is right the session only holds a *pending* step (no
`staff_id`, so nothing is allowed), which POST /auth/sessions/two-factor completes. The session is a signed cookie the
browser can read, so a mailed code is kept only as a keyed hash, and wrong codes are counted in the config table
(api/throttle.py), not in the cookie.
"""

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import struct
import time

from django.conf import settings
from django.middleware.csrf import rotate_token

from osticket.models import Config, Staff

from .auth import fingerprint
from .mail import system
from .problems import Problem

EMAIL, APP = "2fa-email", "auth.agent"
METHODS = {EMAIL: "email", APP: "authenticator"}
LIFETIME = 6 * 60  # PHP: a code is good for 6 minutes
STRIKES = 3  # PHP: three wrong codes end the attempt
STEP, DIGITS = 30, 6


def _config(staff: Staff, key: str) -> str:
    return Config.objects.filter(namespace=f"staff.{staff.pk}", key=key).values_list("value", flat=True).first() or ""


def backend_id(staff: Staff) -> str:
    return _config(staff, "default_2fa")


def _stored(staff: Staff, key: str):
    raw = _config(staff, key)
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return raw


def problem(staff: Staff) -> str | None:
    """Why this agent cannot sign in here yet because of two-factor settings (None: nothing in the way)."""
    chosen = backend_id(staff)
    required = (Config.objects.filter(namespace="core", key="require_agent_2fa").values_list("value", flat=True).first()
                or "") not in ("", "0")
    if not chosen:
        return "This help desk requires two-factor authentication: set it up on the classic panel first." if required else None
    if chosen not in METHODS:
        return "This account uses a two-factor method that is not supported here yet."
    if not _stored(staff, chosen):
        return "This account has not finished setting up two-factor authentication. Do that on the classic panel first."
    return None


def secret_of(staff: Staff) -> str:
    data = _stored(staff, APP)
    key = data.get("config", {}).get("key", "") if isinstance(data, dict) else str(data or "")
    return key


def totp(secret: str, counter: int) -> str:
    try:
        key = base64.b32decode(secret.replace(" ", "").upper() + "=" * (-len(secret.replace(" ", "")) % 8))
    except (binascii.Error, ValueError):
        return ""
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0xF
    value = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10**DIGITS
    return f"{value:0{DIGITS}d}"


def totp_valid(secret: str, code: str, now: float | None = None) -> bool:
    counter = int((time.time() if now is None else now) // STEP)
    wanted = [totp(secret, counter + d) for d in (-1, 0, 1)]
    return bool(secret) and any(w and hmac.compare_digest(w, code) for w in wanted)


def _mac(staff_id: int, nonce: str, code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"2fa:{staff_id}:{nonce}:{code}".encode(), hashlib.sha256).hexdigest()


def begin(request, staff: Staff, method_id: str) -> dict:
    """Start the second step: leave only a pending marker in a fresh session (and mail the code for e-mail 2FA)."""
    pending = {"staff_id": staff.pk, "fp": fingerprint(staff), "method": method_id, "started": int(time.time()), "strikes": 0}
    if method_id == EMAIL:
        code = f"{secrets.randbelow(10**DIGITS):0{DIGITS}d}"
        pending["nonce"] = secrets.token_hex(8)
        pending["mac"] = _mac(staff.pk, pending["nonce"], code)
        if not system.send_template(staff, "email2fa-staff", {"otp": code}):
            raise Problem(503, "unavailable", "The verification code could not be e-mailed. Try again later.")
    request.session.flush()
    request.session["tfa"] = pending
    rotate_token(request)
    return {"status": "two-factor-required", "method": METHODS[method_id], "expires_in": LIFETIME}


def check(pending: dict, staff: Staff, code: str) -> bool:
    if pending["method"] == EMAIL:
        return hmac.compare_digest(_mac(staff.pk, pending.get("nonce", ""), code), pending.get("mac", ""))
    return totp_valid(secret_of(staff), code)
