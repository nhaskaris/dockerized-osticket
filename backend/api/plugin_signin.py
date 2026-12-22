"""What sign-in screens need from plugins: what to show, and signing in whoever the web server in front vouches for."""

from django.middleware.csrf import get_token
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import ldap_auth, plugins, portal, twofa
from .auth import enforce_csrf, sign_in
from .portal_account import _allowed
from .portal_sso import _account_for
from .problems import Problem
from .views import find_staff


class Challenges(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"challenges": plugins.challenges()})


class _Passthru(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def name(self, request) -> str:
        enforce_csrf(request)
        name = plugins.identify(request).strip().lower()
        if "\\" in name:
            name = name.split("\\", 1)[1]
        if not name:
            raise Problem(401, "invalid-credentials", "Invalid login")
        return name


class AgentPassthru(_Passthru):
    def post(self, request):
        name = self.name(request)
        staff = find_staff(ldap_auth.local_name(name.split("@")[0]))
        if not (staff and staff.isactive):
            raise Problem(401, "invalid-credentials", "Invalid login")
        if twofa.configured(staff):
            started = twofa.begin(request._request, staff, twofa.backend_id(staff))
            return Response({**started, "csrf_token": get_token(request._request)}, status=status.HTTP_202_ACCEPTED)
        sign_in(request._request, staff)
        if twofa.needs_setup(staff):
            request._request.session["enrol"] = True
        return Response({"status": "ok"}, status=status.HTTP_201_CREATED)


class UserPassthru(_Passthru):
    def post(self, request):
        name = self.name(request)
        account = _account_for(name) or _account_for(name.split("@")[0])
        if account is None:
            raise Problem(401, "invalid-credentials", "Invalid login")
        _allowed(account)
        portal.sign_in(request, account.user, account)
        return Response({"status": "ok"}, status=status.HTTP_201_CREATED)
