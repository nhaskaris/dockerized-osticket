"""LDAP / Active Directory sign-in for agents: a port of the "LDAP Authentication and Lookup" plugin's staff backend.

An agent whose `backend` is `ldap` proves the password to the directory (a bind) instead of the local hash. The
directory is configured where the plugin keeps it (`plugin.<id>.instance.<id>`): `servers` (or the `domain`, used as the
host: the plugin's DNS SRV lookup is not ported), `tls`, `bind_dn`/`bind_pw` (the search account), `search_base`, `schema`
(`msad`, `2307`, or `auto`: Active Directory when the server says so). Like the plugin: bind as the user's DN built from the
schema; if that fails, find the user with the search account and bind as the DN found. Nothing is created or changed; the
directory only says yes, and the agent must already exist here.
"""

import json
import logging
import re
from urllib.parse import urlparse

from ldap3 import ALL, SUBTREE, Connection, Server
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import escape_rdn

from osticket.models import Config, PluginInstance

from .mail.secrets import SecretMissing, decrypt

log = logging.getLogger("api.ldap")
PLUGIN = "LDAP Authentication and Lookup"
TIMEOUT = 5
AD_CAPABILITY = "1.2.840.113556.1.4.800"
SCHEMAS = {
    "msad": {"dn": "{username}@{domain}", "username": "sAMAccountName", "email": "mail",
             "lookup": "(&(objectCategory=person)(objectClass=user)({attr}={q}))"},
    "2307": {"dn": "uid={username},{search_base}", "username": "uid", "email": "mail",
             "lookup": "(&(objectClass=inetOrgPerson)({attr}={q}))"},
}


def is_ldap(staff) -> bool:
    return (staff.backend or "").split(":")[0].split(".")[0] == "ldap"


def _settings(instance: PluginInstance) -> dict[str, str]:
    namespace = f"plugin.{instance.plugin_id}.instance.{instance.pk}"
    values = dict(Config.objects.filter(namespace=namespace).values_list("key", "value"))
    secret = values.get("bind_pw", "")
    try:
        values["bind_pw"] = (decrypt(secret, namespace) if secret.startswith("$") else secret) or ""
    except SecretMissing:
        values["bind_pw"] = ""
    return values


def directories(*, staff_only: bool = True) -> list[dict[str, str]]:
    found = []
    for instance in PluginInstance.objects.filter(plugin__name=PLUGIN, plugin__isactive=1).order_by("pk"):
        if instance.flags & 1:
            values = _settings(instance)
            if not staff_only or values.get("auth-staff", "1") not in ("0", "", "false"):
                found.append(values)
    return found


def _hosts(values: dict[str, str]) -> list[tuple[str, int | None, bool]]:
    hosts = []
    for h in re.split(r"\s+", values.get("servers", "").strip()):
        if h:
            ssl = h.lower().startswith("ldaps://")
            parsed = urlparse(h if "://" in h else "ldap://" + h)
            if parsed.hostname:
                hosts.append((parsed.hostname, parsed.port, ssl))
    if not hosts and values.get("domain"):
        hosts.append((values["domain"], None, False))
    return hosts


def _search_base(values: dict[str, str]) -> str:
    return values.get("search_base") or ("dc=" + values["domain"].replace(".", ",dc=") if values.get("domain") else "")


def _connect(values: dict[str, str], host, port, ssl, dn: str | None = None, password: str | None = None):
    server = Server(host, port=port, use_ssl=ssl, get_info=ALL, connect_timeout=TIMEOUT)
    conn = Connection(server, user=dn, password=password, receive_timeout=TIMEOUT, raise_exceptions=False)
    if values.get("tls") not in (None, "", "0", "false") and not ssl and not conn.start_tls():
        return None
    return conn if conn.bind() else None


def _schema(values: dict[str, str], conn) -> str:
    wanted = values.get("schema") or "auto"
    if wanted in SCHEMAS:
        return wanted
    caps = []
    if conn.server.info and conn.server.info.other:
        caps = conn.server.info.other.get("supportedCapabilities", [])
    return "msad" if AD_CAPABILITY in caps else "2307"


def _bind_as(values, host, port, ssl, dn: str, password: str) -> bool:
    conn = _connect(values, host, port, ssl, dn, password)
    if conn:
        conn.unbind()
        return True
    return False


def _verify(values: dict[str, str], username: str, password: str) -> bool:
    domain = values.get("domain", "")
    for host, port, ssl in _hosts(values):
        probe = _connect(values, host, port, ssl)  # anonymous: only to learn the schema
        if probe is None:
            continue
        name = _schema(values, probe)
        probe.unbind()
        schema = SCHEMAS[name]
        user = username
        if name == "msad" and "\\" in username:
            domain, user = username.split("\\", 1)
        base = _search_base(values)
        template = {"username": escape_rdn(user), "domain": domain, "search_base": base}
        dn = schema["dn"]
        for key, value in template.items():
            dn = dn.replace("{" + key + "}", value)
        if _bind_as(values, host, port, ssl, dn, password):
            return True
        # the user's DN is not what the template gives: find it with the search account, then bind as it
        searcher = _connect(values, host, port, ssl, values.get("bind_dn") or None, values.get("bind_pw") or None)
        if searcher is None:
            return False
        attr = schema["email"] if "@" in user else schema["username"]
        searcher.search(base, schema["lookup"].format(attr=attr, q=escape_filter_chars(user)), SUBTREE, size_limit=1, attributes=[])
        found = list(searcher.entries)
        searcher.unbind()
        return bool(found) and _bind_as(values, host, port, ssl, found[0].entry_dn, password)
    return False


def verify(username: str, password: str) -> bool:
    """Does a configured directory accept this user and password? (An empty password is an anonymous bind: never.)"""
    if not password or not username.strip():
        return False
    for values in directories():
        try:
            if _verify(values, username.strip(), password):
                return True
        except (LDAPException, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            log.warning("LDAP sign-in could not ask the directory: %s", exc)
    return False


SEARCHED = {"msad": ("mail", "displayName", "sAMAccountName"), "2307": ("mail", "displayName", "cn", "uid")}
PERSON = ("givenName", "sn", "displayName", "cn", "mail", "telephoneNumber")


def _first(entry, name: str) -> str:
    value = entry.entry_attributes_as_dict.get(name) or []
    return str(value[0]).strip() if value else ""


def _person(entry) -> dict:
    full = " ".join(filter(None, [_first(entry, "givenName"), _first(entry, "sn")]))
    return {"name": full or _first(entry, "displayName") or _first(entry, "cn"), "email": _first(entry, "mail"),
            "phone": _first(entry, "telephoneNumber")}


def _lookup(values: dict[str, str], text: str, exact: bool, limit: int) -> list[dict]:
    for host, port, ssl in _hosts(values):
        conn = _connect(values, host, port, ssl, values.get("bind_dn") or None, values.get("bind_pw") or None)
        if conn is None:
            continue
        name = _schema(values, conn)
        q = escape_filter_chars(text)
        if exact:
            wanted = f"(mail={q})"
        else:
            wanted = "(|" + "".join(f"({attr}=*{q}*)" for attr in SEARCHED[name]) + ")"
        person = SCHEMAS[name]["lookup"].split("({attr}")[0].removeprefix("(&")
        conn.search(_search_base(values), f"(&{person}{wanted})", SUBTREE, size_limit=limit, attributes=list(PERSON))
        found = [_person(entry) for entry in conn.entries]
        conn.unbind()
        return found
    return []


def people(text: str, *, exact: bool = False, limit: int = 20) -> list[dict]:
    """The people of the directories who have an e-mail address and match `text` (or have it as that address)."""
    found: dict[str, dict] = {}
    for values in directories(staff_only=False):
        try:
            for person in _lookup(values, text, exact, limit):
                if person["email"]:
                    found.setdefault(person["email"].lower(), person)
        except (LDAPException, OSError, ValueError, KeyError) as exc:
            log.warning("LDAP search could not ask the directory: %s", exc)
    return sorted(found.values(), key=lambda p: (p["name"].lower(), p["email"].lower()))[:limit]


def local_name(username: str) -> str:
    """`DOMAIN\\user` signs in as the local agent `user` (as in the plugin)."""
    return username.split("\\", 1)[1] if "\\" in username else username
