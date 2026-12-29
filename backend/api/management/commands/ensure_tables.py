from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import DatabaseError

from api import audit, install
from api.external import schema


class Command(BaseCommand):
    help = "Create the tables the backend uses and the setup of osTicket does not make (ost_audit), and the columns it adds to others."

    def handle(self, *args, **options):
        try:
            # tables made in a database that is not installed yet would stop the installer on the next start
            if f"{settings.OST_TABLE_PREFIX}config" not in install.tables():
                return
        except DatabaseError:
            pass
        try:
            if audit.create_table():
                self.stdout.write("Created the audit table.")
        except DatabaseError as exc:  # at start-up the database may not be up yet
            self.stderr.write(f"Could not create the audit table: {exc}")
        try:
            if schema.complete():
                self.stdout.write("Added the missing tables and columns.")
        except DatabaseError as exc:
            self.stderr.write(f"Could not add the missing tables and columns: {exc}")
