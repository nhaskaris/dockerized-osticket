"""Single sign-on for agents through the OAuth2/OpenID Connect plugin ("Oauth2 Client", `auth_target` agents).

`GET /auth/external` lists the providers, `GET /auth/external/{id}/start` sends the browser to the provider (state and a
PKCE challenge are kept in the session), and `GET /auth/external/{id}/callback` swaps the code for a token, reads the
user's attributes and signs in the active agent whose username (or, failing that, email) matches. Nothing is ever
created: an unknown user is refused. The provider must have `<this host>/api/v1/auth/external/{id}/callback` registered as
a redirect address. The two-factor rules are the password sign-in's: a set-up agent is asked for the code, a required one
who has none is sent to set it up.

The browser ends up on the sign-in page (`/scp/login.php?sso=...`) or in the app (`/scp/`): `ok`, `code` (the second step
is next), `denied` (no such agent, or not allowed), `error` (the provider failed).
"""

import base64
import hashlib
import json
import logging
import secrets
import urllib.error
import urllib.parse
import urllib.request

from django.http import HttpResponseRedirect
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Config, PluginInstance, Staff

from . import twofa
from .auth import StaffSessionAuthentication, sign_in
from .mail.secrets import SecretMissing, decrypt
from .problems import Problem

log = logging.getLogger("api.sso")
PLUGIN = "Oauth2 Client"
TIMEOUT = 10
SESSION = "sso"


def _config(instance: PluginInstance) -> dict[str, str]:
    namespace = f"plugin.{instance.plugin_id}.instance.{instance.pk}"
    values = dict(Config.objects.filter(namespace=namespace).values_list("key", "value"))
    secret = values.get("clientSecret", "")
    try:
        values["clientSecret"] = (decrypt(secret, namespace) if secret.startswith("$") else secret) or ""
    except SecretMissing:
        values["clientSecret"] = ""
    return values


def _audience(values: dict[str, str], who: str) -> bool:
    try:
        target = next(iter(json.loads(values.get("auth_target", "{}")) or {}), "")
    except ValueError:
        return False
    return target in ("all", who)  # "all": agents and end users; otherwise "agents" or "users"


def providers(who: str = "agents") -> list[tuple[PluginInstance, dict[str, str]]]:
    found = []
    for instance in PluginInstance.objects.filter(plugin__name=PLUGIN, plugin__isactive=1).order_by("name"):
        if instance.flags & 1:  # enabled
            values = _config(instance)
            if _audience(values, who) and values.get("clientId") and values.get("urlAuthorize") and values.get("urlAccessToken"):
                found.append((instance, values))
    return found


def provider(pk: int, who: str = "agents"):
    for instance, values in providers(who):
        if instance.pk == pk:
            return instance, values
    raise Problem(404, "not-found", "No such sign-in provider")


def _redirect_uri(request, pk: int) -> str:
    return request.build_absolute_uri(f"/api/v1/auth/external/{pk}/callback")


def _open(req: urllib.request.Request) -> dict:
    if urllib.parse.urlparse(req.full_url).scheme not in ("http", "https"):  # the admin typed these addresses: still no file:
        raise ValueError("not an http(s) address")
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310  # nosec B310
        return json.loads(r.read())


def _post(url: str, form: dict[str, str]) -> dict:
    return _open(urllib.request.Request(url, urllib.parse.urlencode(form).encode(), {"Accept": "application/json"}))  # noqa: S310


def _get(url: str, token: str) -> dict:
    return _open(urllib.request.Request(url, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}))  # noqa: S310


def _pkce(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def _find(values: dict[str, str], info: dict) -> Staff | None:
    username = str(info.get(values.get("attr_username") or "email") or "").strip()
    email = str(info.get(values.get("attr_email") or "email") or "").strip()
    if username:
        if staff := Staff.objects.filter(username=username).first():
            return staff
        by_mail = list(Staff.objects.filter(email__iexact=username)[:2])
        if len(by_mail) == 1:
            return by_mail[0]
    if email:
        by_mail = list(Staff.objects.filter(email__iexact=email)[:2])
        if len(by_mail) == 1:
            return by_mail[0]
    return None


class Providers(APIView):
    authentication_classes = [StaffSessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"providers": [{"id": i.pk, "name": v.get("auth_name") or i.name, "start": f"/api/v1/auth/external/{i.pk}/start"} for i, v in providers()]})


def authorize(request, pk: int, values: dict[str, str], redirect_uri: str, key: str) -> HttpResponseRedirect:
    """Send the browser to the provider, keeping the state and the PKCE verifier in the session."""
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    request.session[key] = {"state": state, "verifier": verifier, "id": pk}
    query = {
        "response_type": "code", "client_id": values["clientId"], "redirect_uri": redirect_uri, "state": state,
        "scope": " ".join(s.strip() for s in values.get("scopes", "openid,profile,email").split(",") if s.strip()),
        "code_challenge": _pkce(verifier), "code_challenge_method": "S256",
    }
    sep = "&" if "?" in values["urlAuthorize"] else "?"
    return HttpResponseRedirect(values["urlAuthorize"] + sep + urllib.parse.urlencode(query))


def exchange(request, pk: int, redirect_uri: str, key: str, who: str) -> tuple[dict, dict] | None:
    """The provider sent the browser back: (settings, the user's attributes), or None if that did not work out."""
    kept = request.session.pop(key, None) or {}
    code, state = request.query_params.get("code", ""), request.query_params.get("state", "")
    if request.query_params.get("error") or not code or kept.get("id") != pk \
            or not secrets.compare_digest(str(kept.get("state", "")), state):
        return None
    _, values = provider(pk, who)
    try:
        token = _post(values["urlAccessToken"], {
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "client_id": values["clientId"], "client_secret": values["clientSecret"], "code_verifier": kept["verifier"],
        })
        info = _get(values["urlResourceOwnerDetails"], token["access_token"]) \
            if values.get("urlResourceOwnerDetails") and token.get("access_token") else {}
    except (urllib.error.URLError, ValueError, KeyError, OSError) as exc:
        log.warning("single sign-on provider %s failed: %s", pk, exc)
        return None
    return values, info


class Start(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, pk: int):
        _, values = provider(pk)
        return authorize(request, pk, values, _redirect_uri(request, pk), SESSION)


class Callback(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, pk: int):
        if (answered := exchange(request, pk, _redirect_uri(request, pk), SESSION, "agents")) is None:
            return self.back("error")
        values, info = answered
        staff = _find(values, info)
        if not (staff and staff.isactive):
            log.warning("single sign-on: no active agent for %s", info.get(values.get("attr_username") or "email"))
            return self.back("denied")
        if twofa.configured(staff):
            try:
                twofa.begin(request._request, staff, twofa.backend_id(staff))
            except Problem:
                return self.back("error")
            return self.back("code")
        sign_in(request._request, staff)
        if twofa.needs_setup(staff):
            request._request.session["enrol"] = True
        return HttpResponseRedirect("/scp/")

    @staticmethod
    def back(result: str):
        return HttpResponseRedirect(f"/scp/login.php?sso={result}")
