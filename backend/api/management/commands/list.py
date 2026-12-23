from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.admin_lists import Items
from osticket.models import List

from . import _cli


class Command(BaseCommand):
    help = "Show the custom lists, and import or export a list's items (CSV columns: Value, Abbrev, and its properties)."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("show", "export", "import"))
        parser.add_argument("--id", type=int, help="list id (see show)")
        parser.add_argument("-f", "--file", help="CSV file (default: standard input or output)")

    def handle(self, *args, action, id, file, **options):
        if action == "show":
            for row in List.objects.order_by("name"):
                self.stdout.write(f"{row.pk} {row.name}")
            return
        if not id:
            raise CommandError("--id is required (see: list show)")
        with _cli.plain_errors():
            items = Items(id)
        properties = [f for f in items.custom() if f.name]
        if action == "export":
            def line(item):
                shape = items.shape(item)
                return [shape["value"], shape.get("abbreviation", ""), *(shape["properties"].get(str(f.pk), "") for f in properties)]

            _cli.write(self, file, ["Value", "Abbrev", *(f.name for f in properties)], (line(i) for i in items.rows()))
            return
        columns = ("Value", "Abbrev", *(f.name for f in properties))
        rows = _cli.rows(_cli.read(file), columns, {"Abbreviation": "Abbrev"})
        with transaction.atomic():
            for number, row in enumerate(rows, start=1):
                data = {"value": row.get("Value", ""), "properties": {f.name: row[f.name] for f in properties if row.get(f.name)}}
                if row.get("Abbrev"):
                    data["abbreviation"] = row["Abbrev"]
                with _cli.plain_errors(number):
                    items.save(None, data)
        self.stdout.write(f"Imported {len(rows)} list items.")
