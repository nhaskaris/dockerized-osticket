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
from urllib.parse import quote

from django.conf import settings
from django.middleware.csrf import rotate_token
from django.utils import timezone

from osticket.models import Config, Staff

from .auth import fingerprint
from .i18n import N_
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


def required() -> bool:
    """Is two-factor authentication mandatory for agents? Always, unless BACKEND_REQUIRE_2FA=0 and the admin setting
    (Admin Panel > Settings > Agents > Multifactor Authentication) is off."""
    if settings.REQUIRE_AGENT_2FA:
        return True
    value = Config.objects.filter(namespace="core", key="require_agent_2fa").values_list("value", flat=True).first()
    return (value or "") not in ("", "0")


def configured(staff: Staff) -> bool:
    chosen = backend_id(staff)
    return chosen in METHODS and bool(_stored(staff, chosen))


def needs_setup(staff: Staff) -> bool:
    """The agent must set up a second factor before using anything else: it is required and there is none yet, or one was
    chosen and never finished."""
    chosen = backend_id(staff)
    if chosen and chosen not in METHODS:
        return False  # a method this backend cannot run: problem() says so
    return (required() and not chosen) or (bool(chosen) and not configured(staff))


def problem(staff: Staff) -> str | None:
    """Why this agent cannot sign in here because of two-factor settings (None: nothing in the way)."""
    chosen = backend_id(staff)
    if chosen and chosen not in METHODS:
        return N_("This account uses a two-factor method that is not supported here yet.")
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


# ---- setting it up, changing it, resetting it ----------------------------------------------------------------------

SETUP = "tfa_setup"  # the session's pending enrolment: the method and what the code is checked against


def _save(staff: Staff, key: str, value: str) -> None:
    namespace, now = f"staff.{staff.pk}", timezone.now()
    if not Config.objects.filter(namespace=namespace, key=key).update(value=value, updated=now):
        Config.objects.create(namespace=namespace, key=key, value=value, updated=now)


def issuer() -> str:
    return Config.objects.filter(namespace="core", key="helpdesk_title").values_list("value", flat=True).first() or "osTicket"


def otpauth_uri(staff: Staff, secret: str) -> str:
    label = quote(f"{issuer()}:{staff.email or staff.username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer())}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def start_setup(request, staff: Staff, method: str) -> dict:
    """Begin choosing `method` ("email" or "authenticator"): nothing is saved until finish_setup() has seen a right code."""
    pending = {"method": method, "started": int(time.time()), "strikes": 0}
    if method == "authenticator":
        pending["secret"] = new_secret()
        answer = {"method": method, "secret": pending["secret"], "otpauth_uri": otpauth_uri(staff, pending["secret"])}
    else:
        code = f"{secrets.randbelow(10**DIGITS):0{DIGITS}d}"
        pending["nonce"] = secrets.token_hex(8)
        pending["mac"] = _mac(staff.pk, pending["nonce"], code)
        if not staff.email or not system.send_template(staff, "email2fa-staff", {"otp": code}):
            raise Problem(503, "unavailable", "The verification code could not be e-mailed. Try again later.")
        answer = {"method": method, "sent_to": mask(staff.email)}
    request.session[SETUP] = pending
    return {**answer, "expires_in": LIFETIME}


def mask(address: str) -> str:
    name, _, domain = address.partition("@")
    return f"{name[:1]}{'*' * max(len(name) - 1, 1)}@{domain}"


def finish_setup(request, staff: Staff, code: str) -> None:
    """Check the first code; right: the method becomes the agent's second factor and other sessions end."""
    pending = request.session.get(SETUP)
    if not pending:
        raise Problem(409, "no-setup", "Choose a method first.")
    if time.time() - pending["started"] > LIFETIME or pending["strikes"] >= STRIKES:
        request.session.pop(SETUP, None)
        raise Problem(409, "two-factor-expired", "The code expired or there were too many wrong ones. Start again.")
    if pending["method"] == "authenticator":
        ok = totp_valid(pending["secret"], code)
    else:
        ok = hmac.compare_digest(_mac(staff.pk, pending.get("nonce", ""), code), pending.get("mac", ""))
    if not ok:
        request.session[SETUP] = {**pending, "strikes": pending["strikes"] + 1}
        raise Problem(401, "invalid-code", "Invalid Code")
    if pending["method"] == "authenticator":
        backend, value = APP, {"config": {"key": pending["secret"], "external2fa": True}}
    else:
        backend, value = EMAIL, {"config": {"email": staff.email}}
    _save(staff, backend, json.dumps(value, separators=(",", ":")))
    _save(staff, "default_2fa", backend)
    request.session.pop(SETUP, None)
    request.session.pop("enrol", None)
    request.session["fp"] = fingerprint(staff)  # this session goes on; the others (bound to the old setting) end


def clear(staff: Staff) -> None:
    """Remove the agent's second factor (the agent sets it up again at the next sign-in when it is required)."""
    Config.objects.filter(namespace=f"staff.{staff.pk}", key__in=[EMAIL, APP, "default_2fa"]).delete()
