"""Sign-in steps besides the password: the second factor and the forgotten-password flow."""

import logging
import secrets
import string
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Config, Staff

from . import plugins, syslog, throttle, twofa
from .auth import enforce_csrf, fingerprint, sign_in
from .clientip import client_ip
from .mail import system
from .passwords import hash_new
from .problems import Problem
from .views import find_staff, me_payload

log = logging.getLogger("api.signin")
TOKEN_CHARS = string.ascii_letters + string.digits
DELAY = (1.4, 0.25)  # PHP: a reset request takes 1.4 s plus up to 0.25 s whether or not the account exists


def _core(key: str, default: str = "") -> str:
    return Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first() or default


def _limits(request, who: str, *, strike: bool = False, report: bool = False):
    try:
        maximum, window = throttle.settings_from_admin()
        found = throttle.counts(who, client_ip(request), window, strike=strike)
        if report:
            throttle.report(found, maximum, who, client_ip(request))
    except throttle.ThrottleUnavailable:
        raise Problem(503, "unavailable", "Sign-in is not available right now") from None
    return maximum, window, found


# ---- the second factor ----------------------------------------------------------------------------------------

class CodeInput(serializers.Serializer):
    token = serializers.RegexField(r"^\d{4,10}$", max_length=10, error_messages={"invalid": "Invalid Code format"})


class TwoFactor(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def post(self, request):
        enforce_csrf(request)
        data = CodeInput(data=request.data)
        data.is_valid(raise_exception=True)
        session = request._request.session
        pending = session.get("tfa")
        staff = Staff.objects.filter(pk=pending["staff_id"]).first() if pending else None
        if not pending or staff is None or not staff.isactive or pending.get("fp") != fingerprint(staff):
            session.flush()
            raise Problem(401, "authentication-required", "Sign in with your password first.")
        if time.time() - pending["started"] > twofa.LIFETIME or pending["strikes"] >= twofa.STRIKES:
            session.flush()
            raise Problem(401, "two-factor-expired", "The code expired or there were too many wrong ones. Sign in again.")
        maximum, window, found = _limits(request, staff.username)
        if throttle.over_limit(found, maximum):
            raise Problem(429, "too-many-attempts", "Maximum failed login attempts reached. Try again later.")
        if not twofa.check(pending, staff, data.validated_data["token"]):
            _limits(request, staff.username, strike=True, report=True)
            session["tfa"] = {**pending, "strikes": pending["strikes"] + 1}
            raise Problem(401, "invalid-code", "Invalid Code")
        throttle.clear_account(staff.username, client_ip(request), window)
        sign_in(request._request, staff)
        response = Response(me_payload(staff), status=status.HTTP_201_CREATED)
        response["Location"] = "/api/v1/auth/sessions/current"
        return response


# ---- a forgotten password -------------------------------------------------------------------------------------

def resets_allowed() -> bool:
    return _core("allow_pw_reset", "1") not in ("", "0")


class ResetRequestInput(serializers.Serializer):
    username = serializers.CharField(max_length=255)


class PasswordResets(APIView):
    """POST: mail a reset link to the agent. The answer is the same whether or not the account exists."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    def post(self, request):
        enforce_csrf(request)
        data = ResetRequestInput(data=request.data)
        data.is_valid(raise_exception=True)
        if not resets_allowed():
            raise Problem(403, "forbidden", "Password resets are disabled")
        username = data.validated_data["username"].strip()
        plugins.sign_in_check(request, "reset", username)
        started = time.monotonic()
        maximum, _window, found = _limits(request, f"reset:{username}", strike=True)
        if throttle.over_limit(found, maximum):
            raise Problem(429, "too-many-attempts", "Too many reset requests. Try again later.")
        staff = find_staff(username)
        if staff and staff.isactive and staff.passwd and staff.backend in (None, "", "local"):
            self.send(request, staff, username)
        pause = DELAY[0] + secrets.randbelow(1000) / 1000 * DELAY[1]
        if (left := pause - (time.monotonic() - started)) > 0:
            time.sleep(left)
        return Response({"status": "sent"}, status=status.HTTP_202_ACCEPTED)

    def send(self, request, staff: Staff, asked: str) -> None:
        token = "".join(secrets.choice(TOKEN_CHARS) for _ in range(48))  # 290 bits, as the PHP
        try:
            Config.objects.create(namespace="pwreset", key=token, value=str(staff.pk), updated=datetime.now(UTC))
        except DatabaseError:
            log.exception("could not store the reset token of agent %s", staff.pk)
            return
        link = f"{system.base_url()}/scp/pwreset.php?token={token}"
        sent = system.send_template(staff, "pwreset-staff", {"token": token, "reset_link": link, "link": link})
        if not sent:
            Config.objects.filter(namespace="pwreset", key=token).delete()
        syslog.warning("Agent Password Reset",
                       f"Password reset was attempted for agent: {staff.firstname} {staff.lastname}\n\nRequested-User-Id: {asked}\n"
                       f"Source-Ip: {client_ip(request)}\nEmail-Sent-To: {staff.email}\nMailed: {'yes' if sent else 'no'}", alert=False)


class ResetInput(serializers.Serializer):
    username = serializers.CharField(max_length=255)
    new_password = serializers.CharField(max_length=128, trim_whitespace=False)


class PasswordReset(APIView):
    """PUT: the token from the mail, the account and a new password. The agent signs in with it afterwards (so a second
    factor still applies); the PHP signed them in at once and then asked for a new password."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    def put(self, request, token: str):
        enforce_csrf(request)
        data = ResetInput(data=request.data)
        data.is_valid(raise_exception=True)
        username, new = data.validated_data["username"].strip(), data.validated_data["new_password"]
        maximum, _window, found = _limits(request, f"reset-token:{username}")
        if throttle.over_limit(found, maximum):
            raise Problem(429, "too-many-attempts", "Too many attempts. Try again later.")
        if not resets_allowed():
            raise Problem(403, "forbidden", "Password resets are disabled")
        staff = find_staff(username)
        window = int(_core("pw_reset_window", "30") or 0)
        row = Config.objects.filter(namespace="pwreset", key=token[:64]).first()
        valid = bool(staff and staff.isactive and row and row.value == str(staff.pk) and window
                     and row.updated >= datetime.now(UTC) - timedelta(minutes=window) and staff.backend in (None, "", "local"))
        if not valid:
            _limits(request, f"reset-token:{username}", strike=True)
            raise Problem(400, "invalid-token", "Invalid reset token")
        who = SimpleNamespace(username=staff.username, first_name=staff.firstname, last_name=staff.lastname, email=staff.email)
        try:
            validate_password(new, user=who)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)}) from None
        now = datetime.now(UTC)
        try:
            Staff.objects.filter(pk=staff.pk).update(passwd=hash_new(new), change_passwd=False, passwdreset=now, updated=now)
            Config.objects.filter(namespace="pwreset", value=str(staff.pk)).delete()
        except DatabaseError:
            log.exception("could not store the reset password of agent %s", staff.pk)
            raise Problem(503, "unavailable", "Resetting the password is not available right now") from None
        throttle.clear_account(f"reset-token:{username}", client_ip(request), _window)
        return Response(status=status.HTTP_204_NO_CONTENT)

