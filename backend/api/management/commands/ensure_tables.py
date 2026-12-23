from django.core.management.base import BaseCommand
from django.db import DatabaseError

from api import audit


class Command(BaseCommand):
    help = "Create the tables the backend uses and the setup of osTicket does not make (ost_audit)."

    def handle(self, *args, **options):
        try:
            if audit.create_table():
                self.stdout.write("Created the audit table.")
        except DatabaseError as exc:  # at start-up the database may not be up yet
            self.stderr.write(f"Could not create the audit table: {exc}")
