"""Two-factor authentication of the signed-in agent (GET/POST/PUT/DELETE /me/two-factor) and an administrator's reset
(DELETE /agents/{id}/two-factor). The sign-in side is in signin.py and twofa.py."""

from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Staff

from . import throttle, twofa
from .clientip import client_ip
from .passwords import verify
from .problems import Problem


def status_payload(request, staff: Staff) -> dict:
    chosen = twofa.backend_id(staff)
    return {
        "method": twofa.METHODS.get(chosen) if twofa.configured(staff) else None,
        "enabled": twofa.configured(staff),
        "required": twofa.required(),
        "setup_required": twofa.needs_setup(staff),
        "methods": [{"id": "authenticator", "name": "Authenticator app"}, {"id": "email", "name": "Email"}],
        "pending": request._request.session.get(twofa.SETUP, {}).get("method"),
    }


def reauthenticate(request, staff: Staff, password: str) -> None:
    """Changing the second factor asks for the password again (a stolen session alone is not enough)."""
    ip = client_ip(request)
    try:
        maximum, window = throttle.settings_from_admin()
        if throttle.over_limit(throttle.counts(staff.username, ip, window), maximum):
            raise Problem(429, "too-many-attempts", "Too many wrong passwords. Try again later.")
        if not verify(password, staff.passwd).ok:
            throttle.counts(staff.username, ip, window, strike=True)
            raise serializers.ValidationError({"password": ["The password is not right."]})
    except throttle.ThrottleUnavailable:
        raise Problem(503, "unavailable", "Two-factor settings are not available right now") from None


class StartInput(serializers.Serializer):
    method = serializers.ChoiceField(choices=["authenticator", "email"])
    password = serializers.CharField(max_length=128, trim_whitespace=False)


class CodeInput(serializers.Serializer):
    code = serializers.RegexField(r"^\d{6}$", error_messages={"invalid": "Enter the 6-digit code."})


class PasswordInput(serializers.Serializer):
    password = serializers.CharField(max_length=128, trim_whitespace=False)


class MeTwoFactor(APIView):
    enrolment_ok = True  # an agent who still has to set it up uses only this

    def get(self, request):
        return Response(status_payload(request, request.user.staff))

    def post(self, request):
        """Choose a method (authenticator or email): gives the secret to put in the app, or mails a code."""
        data = StartInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        reauthenticate(request, staff, data.validated_data["password"])
        return Response(twofa.start_setup(request._request, staff, data.validated_data["method"]), status=status.HTTP_201_CREATED)

    def put(self, request):
        """Confirm the method with the first code. It becomes the second factor and the agent's other sessions end."""
        data = CodeInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        twofa.finish_setup(request._request, staff, data.validated_data["code"])
        return Response(status_payload(request, Staff.objects.get(pk=staff.pk)))

    def delete(self, request):
        """Turn it off (only where it is not required)."""
        data = PasswordInput(data=request.data)
        data.is_valid(raise_exception=True)
        staff = request.user.staff
        if twofa.required():
            raise Problem(403, "two-factor-required", "This help desk requires two-factor authentication. Ask an administrator to reset it.")
        reauthenticate(request, staff, data.validated_data["password"])
        twofa.clear(staff)
        request._request.session["fp"] = twofa.fingerprint(Staff.objects.get(pk=staff.pk))
        return Response(status=status.HTTP_204_NO_CONTENT)


class AgentTwoFactorReset(APIView):
    """An administrator removes an agent's second factor (a lost phone); the agent sets it up again at the next sign-in."""

    def delete(self, request, agent_id: int):
        if not request.user.staff.isadmin:
            raise Problem(403, "forbidden", "Only an administrator can reset two-factor authentication.")
        agent = Staff.objects.filter(pk=agent_id).first()
        if agent is None:
            raise Problem(404, "not-found", "No such agent")
        twofa.clear(agent)
        return Response(status=status.HTTP_204_NO_CONTENT)
