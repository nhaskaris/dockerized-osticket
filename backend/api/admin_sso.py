"""Admin > Settings > Single sign-on: the OAuth2 / OpenID Connect providers (e.g. Keycloak). They are kept where
osTicket's "Oauth2 Client" plugin kept them, so a site that used it finds its settings here."""

import json
from urllib.parse import urlparse

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from osticket.models import Config, Plugin, PluginInstance

from . import portal_sso, sso
from .admin_common import AdminView, validated
from .directory import invalid
from .mail.secrets import SecretMissing, encrypt
from .problems import Problem

ENABLED = 1
URLS = ("urlAuthorize", "urlAccessToken", "urlResourceOwnerDetails")
ATTRIBUTES = {"attr_username": "email", "attr_email": "email", "attr_givenname": "given_name", "attr_surname": "family_name"}
AUDIENCES = {"all": "Agents and End Users", "agents": "Agents Only", "users": "End Users Only"}


class ProviderInput(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    enabled = serializers.BooleanField(default=True)
    audience = serializers.ChoiceField(choices=tuple(AUDIENCES), default="all")
    clientId = serializers.CharField(max_length=255)
    clientSecret = serializers.CharField(max_length=512, allow_blank=True, default="", trim_whitespace=False)
    urlAuthorize = serializers.CharField(max_length=500)
    urlAccessToken = serializers.CharField(max_length=500)
    urlResourceOwnerDetails = serializers.CharField(max_length=500, allow_blank=True, default="")
    scopes = serializers.CharField(max_length=255, default="openid profile email")
    attr_username = serializers.CharField(max_length=64, default="email")
    attr_email = serializers.CharField(max_length=64, default="email")
    attr_givenname = serializers.CharField(max_length=64, default="given_name")
    attr_surname = serializers.CharField(max_length=64, default="family_name")
    verify_email = serializers.BooleanField(default=True)


def _namespace(instance: PluginInstance) -> str:
    return f"plugin.{instance.plugin_id}.instance.{instance.pk}"


def _stored(instance: PluginInstance) -> dict[str, str]:
    return dict(Config.objects.filter(namespace=_namespace(instance)).values_list("key", "value"))


def _instances():
    return PluginInstance.objects.filter(plugin__name=sso.PLUGIN).select_related("plugin").order_by("pk")


def _find(pk: int) -> PluginInstance:
    if (found := _instances().filter(pk=pk).first()) is None:
        raise Problem(404, "not-found", "No such sign-in provider")
    return found


def _row(request, instance: PluginInstance) -> dict:
    values = _stored(instance)
    try:
        audience = next(iter(json.loads(values.get("auth_target") or "{}")), "all")
    except (ValueError, TypeError):
        audience = "all"
    return {"id": instance.pk, "name": values.get("auth_name") or instance.name,
            "enabled": bool(instance.flags & ENABLED and instance.plugin.isactive),
            "audience": audience, "clientId": values.get("clientId", ""), "has_secret": bool(values.get("clientSecret")),
            **{k: values.get(k, "") for k in URLS}, "scopes": values.get("scopes", "openid profile email"),
            **{k: values.get(k) or default for k, default in ATTRIBUTES.items()},
            "verify_email": values.get("verify_email") != "0",
            "callbacks": {"agents": sso._redirect_uri(request, instance.pk), "users": portal_sso._redirect_uri(request, instance.pk)}}


def _secret(data: dict, instance: PluginInstance | None, subkey: str, old: dict) -> str:
    """The stored form of the secret: the one typed, else the one kept, which only ever goes where it was saved for."""
    if data["clientSecret"]:
        try:
            return encrypt(data["clientSecret"], subkey)
        except SecretMissing:
            raise Problem(409, "no-secret", "The password cannot be stored: the secret salt is not available") from None
    if instance is None or not old.get("clientSecret"):
        raise invalid("clientSecret", "Enter the client secret")
    if data["urlAccessToken"] != old.get("urlAccessToken"):
        raise invalid("clientSecret", "Enter the client secret again: the token address changed")
    return old["clientSecret"]


@transaction.atomic
def _save(data: dict, instance: PluginInstance | None) -> PluginInstance:
    for key in URLS:
        if data[key] and not (urlparse(data[key]).scheme == "https" and urlparse(data[key]).hostname):
            raise invalid(key, "Enter an address that starts with https://")
    now = timezone.now()
    plugin = instance.plugin if instance else (
        Plugin.objects.filter(name=sso.PLUGIN).order_by("-isactive", "pk").first()
        or Plugin.objects.create(name=sso.PLUGIN, install_path="plugins/auth-oauth2.phar", isphar=1, isactive=1,
                                 version="", notes="", installed=now))
    if data["enabled"] and not plugin.isactive:  # switching one on must not wake the others
        PluginInstance.objects.filter(plugin=plugin).update(flags=0)
        Plugin.objects.filter(pk=plugin.pk).update(isactive=1)
    old = _stored(instance) if instance else {}
    if instance is None:
        instance = PluginInstance.objects.create(plugin=plugin, flags=0, name=data["name"], notes="", created=now, updated=now)
    PluginInstance.objects.filter(pk=instance.pk).update(flags=ENABLED if data["enabled"] else 0, name=data["name"], updated=now)
    new = {"auth_name": data["name"], "auth_target": json.dumps({data["audience"]: AUDIENCES[data["audience"]]}),
           "clientSecret": _secret(data, instance if old else None, _namespace(instance), old),
           "verify_email": "1" if data["verify_email"] else "0",
           **{k: data[k] for k in ("clientId", *URLS, "scopes", *ATTRIBUTES)}}
    for key, value in new.items():
        Config.objects.update_or_create(namespace=_namespace(instance), key=key, defaults={"value": value, "updated": now})
    return instance


class Providers(AdminView):
    def get(self, request):
        return Response({"providers": [_row(request, i) for i in _instances()]})

    def post(self, request):
        instance = _save(validated(ProviderInput, request), None)
        return Response(_row(request, _find(instance.pk)), status=201)


class Provider(AdminView):
    def put(self, request, pk: int):
        _save(validated(ProviderInput, request), _find(pk))
        return Response(_row(request, _find(pk)))

    def delete(self, request, pk: int):
        instance = _find(pk)
        with transaction.atomic():
            Config.objects.filter(namespace=_namespace(instance)).delete()
            instance.delete()
        return Response(status=204)
