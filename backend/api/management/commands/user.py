import getpass
import json
import os
from types import SimpleNamespace

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from api import users
from api.mail.notices import system_actor
from api.passwords import hash_new
from osticket.models import Organization, User, UserAccount, UserEmail

from . import _cli


def flag(value: str) -> bool:
    if value.lower() in ("1", "yes", "true", "on"):
        return True
    if value.lower() in ("0", "no", "false", "off"):
        return False
    raise ValueError(value)


def organization(value: str) -> Organization:
    found = Organization.objects.filter(pk=value).first() if value.isdigit() else Organization.objects.filter(name__iexact=value).first()
    if found is None:
        raise CommandError(f"there is no organization {value}")
    return found


CRITERIA = ("account", "isconfirmed", "islocked", "email", "id", "org")


def matching(options):
    found = User.objects.select_related("default_email", "org").order_by("pk")
    accounts = UserAccount.objects.all()
    if options["account"] is not None:
        ids = accounts.values("user_id")
        found = found.filter(pk__in=ids) if options["account"] else found.exclude(pk__in=ids)
    for key, bit in (("isconfirmed", users.CONFIRMED), ("islocked", users.LOCKED)):
        if options[key] is not None:
            ids = [a.user_id for a in accounts if bool(a.status & bit)]
            found = found.filter(pk__in=ids) if options[key] else found.exclude(pk__in=ids)
    if options["email"]:
        found = found.filter(pk__in=UserEmail.objects.filter(address__icontains=options["email"]).values("user_id"))
    if options["id"]:
        found = found.filter(pk=options["id"])
    if options["org"]:
        found = found.filter(org=organization(options["org"]))
    return found


class Command(BaseCommand):
    help = "Import, export, list, activate and lock end users, and set their passwords."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("list", "export", "import", "activate", "lock", "set-password"))
        parser.add_argument("-f", "--file", help="CSV file (default: standard input or output)")
        parser.add_argument("-O", "--org", help="organization name or id (import: put them in it)")
        parser.add_argument("-A", "--account", type=flag, help="yes/no: has an account")
        parser.add_argument("-C", "--isconfirmed", type=flag, help="yes/no")
        parser.add_argument("-L", "--islocked", type=flag, help="yes/no")
        parser.add_argument("-E", "--email")
        parser.add_argument("--id", type=int)
        parser.add_argument("--all", action="store_true", help="activate, lock or set-password on every user")
        parser.add_argument("-m", "--send-mail", action="store_true", help="activate: e-mail the activation link")

    def handle(self, *args, action, **options):
        if action == "import":
            self.load(options)
            return
        if action in ("activate", "lock", "set-password") and not options["all"] and all(options[c] in (None, "") for c in CRITERIA):
            raise CommandError("say which users (--email, --id, --org, ...), or --all for every one")
        found = matching(options)
        if action == "list":
            for u in found:
                org = f" ({u.org.name})" if u.org else ""
                self.stdout.write(f"{u.pk} {u.name} <{users.email_of(u)}>{org}")
        elif action == "export":
            _cli.write(self, options["file"], ["Name", "Email"], ([u.name, users.email_of(u)] for u in found))
        elif action == "activate":
            self.activate(found, options["send_mail"])
        elif action == "lock":
            self.lock(found)
        else:
            self.set_password(found)

    def load(self, options):
        org = organization(options["org"]) if options["org"] else None
        actor = system_actor()
        actor.permissions = json.dumps({users.CREATE: 1, users.EDIT: 1})
        text = _cli.read(options["file"])
        with transaction.atomic(), _cli.plain_errors():
            count = users.import_text(actor, text)
            if org:
                for row in users.parse_rows(text):
                    owner = UserEmail.objects.select_related("user").get(address__iexact=row["email"]).user
                    users.set_organization(owner, org)
        self.stdout.write(f"Imported {count} users.")

    def activate(self, found, send_mail):
        made = 0
        for user in found:
            account = users.account_of(user)
            if account is None:
                account = UserAccount.objects.create(user=user, status=0, registered=timezone.now())
                made += 1
            if send_mail and not account.status & users.CONFIRMED:
                try:
                    users.send_access_link(user, account, "registration-client")
                except Exception as exc:  # noqa: BLE001 - one address failing must not stop the rest
                    self.stderr.write(f"Could not e-mail {users.email_of(user)}: {getattr(exc, 'detail', exc)}")
        self.stdout.write(f"Created {made} accounts.")

    def lock(self, found):
        count = 0
        for user in found:
            if users.account_of(user) is None:
                self.stderr.write(f"{user.name} has no account.")
                continue
            users.set_locked(user, True)
            count += 1
        self.stdout.write(f"Locked {count} accounts.")

    def set_password(self, found):
        accounts = {a.user_id: a for a in UserAccount.objects.filter(user__in=found)}
        if not accounts:
            raise CommandError("none of these users has an account (see: user activate)")
        password = os.environ.get("NEW_PASSWORD") or getpass.getpass(f"New password for {len(accounts)} users: ")
        for user in found:
            if account := accounts.get(user.pk):
                who = SimpleNamespace(username=account.username or "", first_name=user.name, last_name="", email=users.email_of(user))
                try:
                    validate_password(password, user=who)
                except ValidationError as exc:
                    raise CommandError(" ".join(exc.messages)) from None
        UserAccount.objects.filter(pk__in=[a.pk for a in accounts.values()]).update(passwd=hash_new(password))
        self.stdout.write(f"Updated {len(accounts)} users.")
