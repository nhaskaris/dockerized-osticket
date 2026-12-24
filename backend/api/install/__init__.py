"""A first install: the tables and starting data of a fresh osTicket (seed.sql, written by dev/seed.sh from PHP's own
installer), then the site's own name, addresses and first administrator, as PHP's setup/ did."""

import os
import zoneinfo
from pathlib import Path
from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth.password_validation import get_password_validators, validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection
from django.utils import timezone

from osticket.models import Config, Email, FormEntryValue, Staff, Ticket

from ..mail.secrets import SecretMissing, secret_salt
from ..passwords import hash_new

SEED = Path(__file__).with_name("seed.sql")
# of the schema in seed.sql (upgrader/streams/core.sig); written last, so it also marks a finished install
SCHEMA_SIGNATURE = "a0797b1b0e2e0b2bfa02c6386cc2538a"
REFUSED_NAMES = {"admin", "admins", "username", "osticket"}


class InstallError(Exception):
    pass


def tables() -> list[str]:
    prefix = settings.OST_TABLE_PREFIX
    return [t for t in connection.introspection.table_names() if t.startswith(prefix)]


def installed() -> bool:
    if f"{settings.OST_TABLE_PREFIX}config" not in tables():
        return False
    from ..upgrade import signature  # here: upgrade imports this module

    return signature() is not None


def settings_from(env) -> dict:
    """The same variables docker-entrypoint.sh gave PHP's installer."""
    values = {
        "name": env.get("OST_NAME") or "osTicket Support",
        "url": env.get("OST_HELPDESK_URL") or f"http://localhost:{env.get('WEB_PORT') or '8080'}/",
        "email": env.get("OST_EMAIL") or "support@example.com",
        "firstname": env.get("OST_FNAME") or "Admin",
        "lastname": env.get("OST_LNAME") or "User",
        "admin_email": env.get("OST_ADMIN_EMAIL") or "admin@example.com",
        "username": env.get("OST_USERNAME") or "",
        "password": env.get("OST_PASSWD") or "",
        "timezone": env.get("OST_TIMEZONE") or "UTC",
    }
    wrong = []
    for key, name in (("email", "OST_EMAIL"), ("admin_email", "OST_ADMIN_EMAIL")):
        try:
            validate_email(values[key])
        except ValidationError:
            wrong.append(f"{name} is not an e-mail address")
    if values["email"].lower() == values["admin_email"].lower():
        wrong.append("OST_ADMIN_EMAIL must differ from OST_EMAIL, the help desk's own address")
    url = urlparse(values["url"])
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.query or url.fragment:
        wrong.append("OST_HELPDESK_URL must be an http or https address")
    if len(values["username"]) < 2 or values["username"].lower() in REFUSED_NAMES:
        wrong.append("OST_USERNAME is needed, and it cannot be admin, admins, username or osticket")
    if values["timezone"] not in zoneinfo.available_timezones():
        wrong.append("OST_TIMEZONE is not a time zone, such as Europe/Athens")
    # not the plugins' own password rule: it reads settings from tables that do not exist yet
    rules = get_password_validators([v for v in settings.AUTH_PASSWORD_VALIDATORS if not v["NAME"].startswith("api.")])
    try:
        validate_password(values["password"], password_validators=rules, user=Staff(
            username=values["username"], email=values["admin_email"], firstname=values["firstname"], lastname=values["lastname"]))
    except ValidationError as exc:
        wrong.append("OST_PASSWD: " + " ".join(exc.messages))
    try:
        secret_salt()
    except SecretMissing:
        wrong.append("OST_SECRET_SALT is needed: a long random text that never changes (mail passwords are locked with it)")
    if wrong:
        raise InstallError("; ".join(wrong))
    values["url"] = values["url"].rstrip("/") + "/"
    return values


def statements() -> list[str]:
    text = SEED.read_text(encoding="utf-8").replace("%TABLE_PREFIX%", settings.OST_TABLE_PREFIX)
    # mysqldump writes a newline inside a value as \n, so ";" at the end of a line only ever ends a statement
    return [s for s in (part.strip().removesuffix(";") for part in text.split(";\n")) if s]


def load() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT @@SESSION.sql_mode")
        mode = cursor.fetchone()[0]
        cursor.execute("SET SESSION sql_mode=''")  # as osTicket's installer runs: its tables rely on it
        try:
            for statement in statements():
                cursor.execute(statement)
        finally:
            cursor.execute("SET SESSION sql_mode=%s", [mode])


def _set(key: str, value: str) -> None:
    Config.objects.filter(namespace="core", key=key).update(value=value, updated=timezone.now())


def personalise(values: dict) -> None:
    now = timezone.now()
    Staff.objects.filter(pk=1).update(
        username=values["username"], firstname=values["firstname"], lastname=values["lastname"], email=values["admin_email"],
        passwd=hash_new(values["password"]), passwdreset=now, created=now, updated=now)
    domain = values["email"].rsplit("@", 1)[1]
    for key, address in (("default_email_id", values["email"]), ("alert_email_id", f"alerts@{domain}")):
        Email.objects.filter(pk=int(Config.objects.get(namespace="core", key=key).value)).update(email=address)
    Email.objects.filter(email="noreply@example.com").update(email=f"noreply@{domain}")
    for key, value in (("admin_email", values["admin_email"]), ("helpdesk_url", values["url"]),
                       ("helpdesk_title", values["name"]), ("default_timezone", values["timezone"])):
        _set(key, value)
    FormEntryValue.objects.filter(entry__object_type="C", field__name="name").update(value=values["name"])
    Ticket.objects.update(est_duedate=None)  # the welcome ticket's was counted from the day the seed was made
    Config.objects.create(namespace="core", key="schema_signature", value=SCHEMA_SIGNATURE, updated=now)


def install(env=os.environ) -> bool:
    """False when this database already holds a finished install, which is left untouched."""
    if installed():
        return False
    # ost_audit may be there already: the backend makes it at every start
    if found := [t for t in tables() if t != f"{settings.OST_TABLE_PREFIX}audit"]:
        raise InstallError(f"the database already has {len(found)} tables starting with {settings.OST_TABLE_PREFIX} but no "
                           "finished install; nothing was changed. Empty the database, or use another prefix.")
    values = settings_from(env)
    load()
    personalise(values)
    return True
