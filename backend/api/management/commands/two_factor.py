"""Two-factor authentication from the command line.

  manage.py two_factor status                 who has it, and whether it is required
  manage.py two_factor reset <username>       remove an agent's second factor (a lost phone, nobody else can sign in)
  manage.py two_factor require on|off         the admin setting "Require agents to turn on 2FA" (the PHP panel follows it)
"""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from api import twofa
from osticket.models import Config, Staff


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["status", "reset", "require"])
        parser.add_argument("value", nargs="?", default="")

    def handle(self, *args, action, value, **options):
        if action == "status":
            self.stdout.write(f"Required: {'yes' if twofa.required() else 'no'} "
                              f"(BACKEND_REQUIRE_2FA and the admin setting)")
            for staff in Staff.objects.filter(isactive=1).order_by("username"):
                method = twofa.METHODS.get(twofa.backend_id(staff)) if twofa.configured(staff) else None
                self.stdout.write(f"  {staff.username:<24} {method or '-'}")
        elif action == "reset":
            staff = Staff.objects.filter(username=value).first()
            if staff is None:
                raise CommandError(f"No agent named {value!r}")
            twofa.clear(staff)
            self.stdout.write(f"Two-factor authentication of {staff.username} removed; it is set up again at the next sign-in.")
        else:
            if value not in ("on", "off"):
                raise CommandError("Use: two_factor require on|off")
            number = "1" if value == "on" else "0"
            if not Config.objects.filter(namespace="core", key="require_agent_2fa").update(value=number, updated=timezone.now()):
                Config.objects.create(namespace="core", key="require_agent_2fa", value=number, updated=timezone.now())
            self.stdout.write(f"The admin setting 'require_agent_2fa' is now {value}.")
