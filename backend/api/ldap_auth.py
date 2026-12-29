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
import ssl as tls_library
from urllib.parse import urlparse

from ldap3 import ALL, SUBTREE, Connection, Server, Tls
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import escape_rdn

from osticket.models import Config, PluginInstance

from .i18n.current import say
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


def on(value: str | None, default: bool = False) -> bool:
    return default if value in (None, "") else value not in ("0", "false")


def choice(value: str | None) -> str:
    """PHP keeps a choice as {"key": "label"}."""
    if value and value.startswith("{"):
        try:
            return next(iter(json.loads(value)), "")
        except ValueError:
            return ""
    return value or ""


def _open(values: dict[str, str], host, port, ssl, dn: str | None = None, password: str | None = None) -> Connection:
    """A connection, encrypted when asked for, not yet bound. The certificate is checked unless switched off."""
    check = tls_library.CERT_REQUIRED if on(values.get("verify_cert"), True) else tls_library.CERT_NONE
    server = Server(host, port=port, use_ssl=ssl, tls=Tls(validate=check), get_info=ALL, connect_timeout=TIMEOUT)
    conn = Connection(server, user=dn, password=password, receive_timeout=TIMEOUT, raise_exceptions=False)
    if on(values.get("tls")) and not ssl:
        conn.open(read_server_info=False)
        if not conn.start_tls(read_server_info=False):
            raise LDAPException("StartTLS was refused")
    return conn


def _connect(values: dict[str, str], host, port, ssl, dn: str | None = None, password: str | None = None):
    conn = _open(values, host, port, ssl, dn, password)
    return conn if conn.bind() else None


def _schema(values: dict[str, str], conn) -> str:
    wanted = choice(values.get("schema")) or "auto"
    if wanted in SCHEMAS:
        return wanted
    info = conn.server.info
    caps = (info.raw or {}).get("supportedCapabilities", []) if info else []  # ldap3 leaves it out of info.other
    return "msad" if AD_CAPABILITY.encode() in caps or AD_CAPABILITY in caps else "2307"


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
    given, last = _first(entry, "givenName"), _first(entry, "sn")
    name = f"{given} {last}" if given and last else _first(entry, "displayName") or _first(entry, "cn") or given or last
    return {"name": name, "email": _first(entry, "mail"),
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


def check(values: dict[str, str], username: str = "", password: str = "") -> list[dict]:  # nosec B107
    """Try the settings and say how far it got, as a list of {ok, text}."""
    steps: list[dict] = []

    def step(ok: bool, text: str) -> bool:
        steps.append({"ok": ok, "text": text})
        return ok

    for host, port, ssl in _hosts(values):
        try:
            conn = _open(values, host, port, ssl, values.get("bind_dn") or None, values.get("bind_pw") or None)
            bound = conn.bind()
        except (LDAPException, OSError, ValueError) as exc:
            step(False, say("Could not connect to %s: %s", host, str(exc)[:200]))
            continue
        step(True, say("Connected to %s", host))
        if not step(bound, say("The search account was accepted") if bound
                    else say("The search account was refused: %s", conn.result.get("description", ""))):
            return steps
        try:
            name = _schema(values, conn)
            person = SCHEMAS[name]["lookup"].split("({attr}")[0].removeprefix("(&")
            conn.search(_search_base(values), f"(&{person})", SUBTREE, size_limit=5, attributes=[])
            count = len(conn.entries)
            step(count > 0, say("Found people under %s", _search_base(values)) if count
                 else say("Found nobody under %s: check the search base and the type of directory", _search_base(values)))
            conn.unbind()
            if username:
                accepted = bool(password) and _verify(values, username, password)
                step(accepted, say("The directory accepted this user and password") if accepted
                     else say("The directory refused this user and password"))
        except (LDAPException, OSError, ValueError, KeyError) as exc:
            step(False, say("The search failed: %s", str(exc)[:200]))
        return steps
    if not steps:
        step(False, say("Enter a server or a domain"))
    return steps


def local_name(username: str) -> str:
    """`DOMAIN\\user` signs in as the local agent `user` (as in the plugin)."""
    return username.split("\\", 1)[1] if "\\" in username else username
