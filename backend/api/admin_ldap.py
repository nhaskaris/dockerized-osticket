"""Admin > Settings > LDAP: the directories agents sign in against and users are imported from. They are kept where
osTicket's "LDAP Authentication and Lookup" plugin kept them, so a site that used it finds its settings here."""

from urllib.parse import urlparse

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from osticket.models import Config, Plugin, PluginInstance, Staff

from . import ldap_auth
from .admin_common import AdminView, validated
from .directory import invalid
from .mail.secrets import SecretMissing, encrypt
from .problems import Problem

ENABLED = 1
TARGET = ("servers", "domain", "tls", "verify_cert", "bind_dn")  # where the stored password is sent, and how


class DirectoryInput(serializers.Serializer):
    name = serializers.CharField(max_length=255, allow_blank=True, required=False, default="")
    enabled = serializers.BooleanField(default=True)
    servers = serializers.CharField(max_length=1000, allow_blank=True, default="")
    domain = serializers.CharField(max_length=255, allow_blank=True, default="")
    tls = serializers.BooleanField(default=False)
    verify_cert = serializers.BooleanField(default=True)
    search_base = serializers.CharField(max_length=500, allow_blank=True, default="")
    bind_dn = serializers.CharField(max_length=500, allow_blank=True, default="")
    bind_pw = serializers.CharField(max_length=256, allow_blank=True, default="", trim_whitespace=False)
    schema = serializers.ChoiceField(choices=("auto", "msad", "2307"), default="auto")
    agent_sign_in = serializers.BooleanField(default=True)


class TestInput(DirectoryInput):
    id = serializers.IntegerField(required=False, allow_null=True, default=None)
    username = serializers.CharField(max_length=128, allow_blank=True, default="")
    password = serializers.CharField(max_length=256, allow_blank=True, default="", trim_whitespace=False)


def _clean(data: dict) -> dict[str, str]:
    """The stored form of the settings, without the password."""
    servers = data["servers"].replace(",", " ").split()
    for server in servers:
        parsed = urlparse(server if "://" in server else "ldap://" + server)
        try:
            ok = parsed.scheme in ("ldap", "ldaps") and bool(parsed.hostname) and parsed.port != 0
        except ValueError:
            ok = False
        if not ok:
            raise invalid("servers", "Enter a server as host, host:port or ldaps://host")
    if not servers and not data["domain"].strip():
        raise invalid("servers", "Enter a server or a domain")
    if not data["search_base"].strip() and not data["domain"].strip():
        raise invalid("search_base", "Enter the search base or the domain")
    return {"servers": " ".join(servers), "domain": data["domain"].strip(), "tls": "1" if data["tls"] else "0",
            "verify_cert": "1" if data["verify_cert"] else "0", "search_base": data["search_base"].strip(),
            "bind_dn": data["bind_dn"].strip(), "schema": data["schema"],
            "auth-staff": "1" if data["agent_sign_in"] else "0"}


def _namespace(instance: PluginInstance) -> str:
    return f"plugin.{instance.plugin_id}.instance.{instance.pk}"


def _stored(instance: PluginInstance) -> dict[str, str]:
    return dict(Config.objects.filter(namespace=_namespace(instance)).values_list("key", "value"))


def _password(data: dict, new: dict, instance: PluginInstance | None) -> str:
    """The one typed, else the stored one, which is never sent anywhere else than it was saved for."""
    if not new["bind_dn"]:
        return ""
    if data["bind_pw"]:
        return data["bind_pw"]
    if instance is None or not (old := _stored(instance)).get("bind_pw"):
        return ""
    before = {"tls": "1" if ldap_auth.on(old.get("tls")) else "0",
              "verify_cert": "1" if ldap_auth.on(old.get("verify_cert"), True) else "0",
              "servers": " ".join(old.get("servers", "").split())}
    if any(new[k] != before.get(k, old.get(k, "")) for k in TARGET):
        raise invalid("bind_pw", "Enter the password again: the server or the account changed")
    return ldap_auth._settings(instance)["bind_pw"]


def _instances():
    return PluginInstance.objects.filter(plugin__name=ldap_auth.PLUGIN).select_related("plugin").order_by("pk")


def _find(pk: int) -> PluginInstance:
    if (found := _instances().filter(pk=pk).first()) is None:
        raise Problem(404, "not-found", "No such directory")
    return found


def _row(instance: PluginInstance) -> dict:
    values = _stored(instance)
    return {"id": instance.pk, "name": instance.name, "enabled": bool(instance.flags & ENABLED and instance.plugin.isactive),
            "servers": values.get("servers", ""), "domain": values.get("domain", ""), "tls": ldap_auth.on(values.get("tls")),
            "verify_cert": ldap_auth.on(values.get("verify_cert"), True), "search_base": values.get("search_base", ""),
            "bind_dn": values.get("bind_dn", ""), "has_password": bool(values.get("bind_pw")),
            "schema": ldap_auth.choice(values.get("schema")) or "auto",
            "agent_sign_in": ldap_auth.on(values.get("auth-staff"), True)}


def _plugin() -> Plugin:
    found = Plugin.objects.filter(name=ldap_auth.PLUGIN).order_by("-isactive", "pk").first()
    return found or Plugin.objects.create(name=ldap_auth.PLUGIN, install_path="plugins/auth-ldap.phar", isphar=1, isactive=1,
                                          version="", notes="", installed=timezone.now())


@transaction.atomic
def _save(data: dict, instance: PluginInstance | None) -> PluginInstance:
    new = _clean(data)
    password = _password(data, new, instance)
    now = timezone.now()
    plugin = instance.plugin if instance else _plugin()
    if data["enabled"] and not plugin.isactive:  # switching one on must not wake the others
        PluginInstance.objects.filter(plugin=plugin).update(flags=0)
        Plugin.objects.filter(pk=plugin.pk).update(isactive=1)
    name = data["name"].strip() or data["domain"].strip() or new["servers"].split(" ")[0]
    if instance is None:
        instance = PluginInstance.objects.create(plugin=plugin, flags=0, name=name[:255], notes="", created=now, updated=now)
    PluginInstance.objects.filter(pk=instance.pk).update(flags=ENABLED if data["enabled"] else 0, name=name[:255], updated=now)
    try:
        new["bind_pw"] = encrypt(password, _namespace(instance)) if password else ""
    except SecretMissing:
        raise Problem(409, "no-secret", "The password cannot be stored: the secret salt is not available") from None
    for key, value in new.items():
        Config.objects.update_or_create(namespace=_namespace(instance), key=key, defaults={"value": value, "updated": now})
    return instance


class Directories(AdminView):
    def get(self, request):
        agents = sum(ldap_auth.is_ldap(a) for a in Staff.objects.exclude(backend=None).exclude(backend=""))
        return Response({"directories": [_row(i) for i in _instances()], "agents": agents})

    def post(self, request):
        instance = _save(validated(DirectoryInput, request), None)
        return Response(_row(_find(instance.pk)), status=201)


class Directory(AdminView):
    def put(self, request, pk: int):
        _save(validated(DirectoryInput, request), _find(pk))
        return Response(_row(_find(pk)))

    def delete(self, request, pk: int):
        instance = _find(pk)
        with transaction.atomic():
            Config.objects.filter(namespace=_namespace(instance)).delete()
            instance.delete()
        return Response(status=204)


class Test(AdminView):
    def post(self, request):
        data = validated(TestInput, request)
        new = _clean(data)
        new["bind_pw"] = _password(data, new, _find(data["id"]) if data["id"] else None)
        return Response({"steps": ldap_auth.check(new, ldap_auth.local_name(data["username"].strip()), data["password"])})
