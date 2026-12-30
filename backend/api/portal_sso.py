"""End users signing in through the OAuth2 / OpenID Connect plugin, registering on first use (OAuth2UserAuthBackend).

`<this host>/api/v1/portal/auth/{id}/callback` has to be registered at the provider. The browser ends up on
`/tickets.php`, or on `/login.php?sso=denied|error`.
"""

import logging

from django.db import transaction
from django.http import HttpResponseRedirect
from django.utils import timezone

from osticket.models import User, UserAccount, UserEmail

from . import directory, sso
from .create import USER_FORM_ID, org_for_domain
from .portal import CONFIRMED, LOCKED, PortalView, core, sign_in
from .problems import Problem
from .users import _copy, clean_email, clean_name

log = logging.getLogger("api.portal.sso")
SESSION = "sso_portal"


def listed() -> list[dict]:
    return [{"id": i.pk, "name": v.get("auth_name") or i.name, "start": f"/api/v1/portal/auth/{i.pk}/start"}
            for i, v in sso.providers("users")]


def _redirect_uri(request, pk: int) -> str:
    return request.build_absolute_uri(f"/api/v1/portal/auth/{pk}/callback")


def _attribute(info: dict, values: dict, name: str, fallback: str) -> str:
    return str(info.get(values.get(name) or fallback) or "").strip()


def _account_for(username: str) -> UserAccount | None:
    accounts = UserAccount.objects.select_related("user", "user__default_email")
    if "@" in username:
        return accounts.filter(user__emails__address__iexact=username).first()
    return accounts.filter(username__iexact=username).first()


@transaction.atomic
def _register(username: str, email: str, name: str) -> UserAccount:
    """A first sign-in creates the account, confirmed: the provider has vouched for the address."""
    address = UserEmail.objects.filter(address__iexact=email).select_related("user", "user__default_email").first()
    now = timezone.now()
    if address:
        user = address.user
        if account := UserAccount.objects.filter(user=user).first():
            return account
    else:
        user = User.objects.create(org=org_for_domain(email), default_email=None, status=0, name=clean_name(name),
                                   created=now, updated=now)
        user.default_email = UserEmail.objects.create(user=user, flags=0, address=email)
        user.save()
        directory.add_entry(USER_FORM_ID, "U", user.pk, {})
        _copy(user, {})
    free = "@" not in username and not UserAccount.objects.filter(username__iexact=username).exists()
    return UserAccount.objects.create(user=user, status=CONFIRMED, registered=now, username=username if free else None,
                                      timezone=core("default_timezone") or None)


def account_of_claims(values: dict, info: dict) -> UserAccount | None:
    if values.get("verify_email") != "0" and info.get("email_verified") in (False, "false"):
        log.warning("single sign-on: the provider says the address is not verified")
        return None  # an address the provider has not checked proves nothing about whose account it is
    username = _attribute(info, values, "attr_username", "email")
    if not username:
        log.warning("single sign-on: no username claim, only %s", ", ".join(sorted(info)))
        return None
    if account := _account_for(username):
        return account
    email = _attribute(info, values, "attr_email", "email") or username
    if core("client_registration", "public") == "disabled":
        log.warning("single sign-on: no account for that address and registration is disabled")
        return None
    name = " ".join(filter(None, (_attribute(info, values, "attr_givenname", "given_name"),
                                  _attribute(info, values, "attr_surname", "family_name")))) or username
    try:
        return _register(username, clean_email(email), name)
    except Problem:
        return None


class Start(PortalView):
    def get(self, request, pk: int):
        _, values = sso.provider(pk, "users")
        return sso.authorize(request, pk, values, _redirect_uri(request, pk), SESSION)


class Callback(PortalView):
    def get(self, request, pk: int):
        answered = sso.exchange(request, pk, _redirect_uri(request, pk), SESSION, "users")
        if answered is None:
            return HttpResponseRedirect("/login.php?sso=error")
        account = account_of_claims(*answered)
        if account is None or account.status & LOCKED or not account.status & CONFIRMED:
            log.warning("single sign-on: an end user was refused by provider %s", pk)
            return HttpResponseRedirect("/login.php?sso=denied")
        sign_in(request, account.user, account)
        return HttpResponseRedirect("/tickets.php")
