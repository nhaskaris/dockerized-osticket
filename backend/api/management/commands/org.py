from django.core.management.base import BaseCommand
from django.db import transaction

from api import organizations
from osticket.models import Organization

from . import _cli


class Command(BaseCommand):
    help = "Import and export organizations (a CSV with a Name column)."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("export", "import"))
        parser.add_argument("-f", "--file", help="CSV file (default: standard input or output)")

    def handle(self, *args, action, file, **options):
        if action == "export":
            _cli.write(self, file, ["Name"], ([o.name] for o in Organization.objects.order_by("name")))
            return
        made, skipped = 0, 0
        with transaction.atomic():
            for number, row in enumerate(_cli.rows(_cli.read(file), ("Name",)), start=1):
                name = row.get("Name", "")
                if name and Organization.objects.filter(name__iexact=name).exists():
                    skipped += 1
                    continue
                with _cli.plain_errors(number):
                    organizations.add({"name": name})
                made += 1
        self.stdout.write(f"Imported {made} organizations, skipped {skipped} that exist.")
