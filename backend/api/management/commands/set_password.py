import getpass
import os

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from api.passwords import hash_new
from osticket.models import Staff


class Command(BaseCommand):
    help = "Set an agent's password from the server, for when nobody can sign in (asks for it, or NEW_PASSWORD)."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, username, **options):
        agent = Staff.objects.filter(username=username).first()
        if agent is None:
            raise CommandError(f"there is no agent {username}")
        password = os.environ.get("NEW_PASSWORD") or getpass.getpass("New password: ")
        try:
            validate_password(password, user=agent)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from None
        now = timezone.now()
        Staff.objects.filter(pk=agent.pk).update(passwd=hash_new(password), passwdreset=now, updated=now)
        self.stdout.write(f"Password of {username} set.")
