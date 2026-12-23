from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from api import admin_agents
from osticket.models import Config, Department, Role, Staff, StaffDeptAccess, Team, TeamMember

from . import _cli

COLUMNS = ("First Name", "Last Name", "Email", "UserName")


def _named(model, value: str, what: str):
    found = model.objects.filter(pk=value).first() if value.isdigit() else model.objects.filter(name__iexact=value).first()
    if found is None:
        raise CommandError(f"there is no {what} {value}")
    return found


def matching(options):
    agents = Staff.objects.all()
    if options["username"]:
        agents = agents.filter(username__icontains=options["username"])
    if options["email"]:
        agents = agents.filter(email__icontains=options["email"])
    if options["id"]:
        agents = agents.filter(pk=options["id"])
    if dept := options["dept"]:
        ids = list(Department.objects.filter(Q(pk=dept) if dept.isdigit() else Q(name__icontains=dept)).values_list("pk", flat=True))
        agents = agents.filter(Q(dept_id__in=ids) | Q(pk__in=StaffDeptAccess.objects.filter(dept_id__in=ids).values("staff_id")))
    if team := options["team"]:
        ids = list(Team.objects.filter(Q(pk=team) if team.isdigit() else Q(name__icontains=team)).values_list("pk", flat=True))
        agents = agents.filter(pk__in=TeamMember.objects.filter(team_id__in=ids).values("staff_id"))
    return agents.order_by("pk")


class Command(BaseCommand):
    help = "Import, export and list agents (CSV columns: First Name, Last Name, Email, UserName)."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("list", "export", "import"))
        parser.add_argument("-f", "--file", help="CSV file (default: standard input or output)")
        parser.add_argument("-U", "--username")
        parser.add_argument("-E", "--email")
        parser.add_argument("--id", type=int)
        parser.add_argument("-D", "--dept", help="department name or id the agent has access to")
        parser.add_argument("-T", "--team", help="team name or id")
        parser.add_argument("--department", help="import: their department (default: the help desk's)")
        parser.add_argument("--role", help="import: their role (default: the first role)")
        parser.add_argument("-w", "--welcome", action="store_true", help="import: e-mail each a link to set a password")

    def handle(self, *args, action, **options):
        if action == "list":
            for a in matching(options):
                self.stdout.write(f"{a.pk}\t{a.firstname} {a.lastname}\t<{a.email}>\t{a.username}")
        elif action == "export":
            _cli.write(self, options["file"], list(COLUMNS),
                       ([a.firstname, a.lastname, a.email, a.username] for a in matching(options)))
        else:
            self.load(options)

    def load(self, options):
        default = Config.objects.filter(namespace="core", key="default_dept_id").values_list("value", flat=True).first()
        dept = _named(Department, options["department"] or str(default or 1), "department")
        role = _named(Role, options["role"], "role") if options["role"] else Role.objects.order_by("pk").first()
        if role is None:
            raise CommandError("there is no role; create one first")
        rows = _cli.rows(_cli.read(options["file"]), COLUMNS, {"Email Address": "Email"})
        made, skipped = [], 0
        with transaction.atomic():
            for number, row in enumerate(rows, start=1):
                if Staff.objects.filter(username__iexact=row.get("UserName", "")).exists():
                    skipped += 1
                    continue
                data = {"firstname": row.get("First Name", ""), "lastname": row.get("Last Name", ""), "email": row.get("Email", ""),
                        "username": row.get("UserName", ""), "department": dept.pk, "role": role.pk}
                with _cli.plain_errors(number):
                    made.append(admin_agents.save(None, data))
        self.stdout.write(f"Imported {len(made)} agents, skipped {skipped} whose username exists.")
        if options["welcome"]:
            for agent in made:
                if not admin_agents.send_access_mail(agent, "registration-staff"):
                    self.stderr.write(f"Could not e-mail {agent.username}.")
        elif made:
            self.stdout.write("They have no password yet: use --welcome, or set_password.")
