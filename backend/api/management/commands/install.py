import os
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import OperationalError, connection

from api import install


class Command(BaseCommand):
    help = "Set up an empty database: tables, starting data and the first administrator (from the OST_* variables)."

    def add_arguments(self, parser):
        parser.add_argument("--auto", action="store_true",
                            help="At start-up: only when OST_AUTO_INSTALL=1, waiting for the database, never failing.")

    def handle(self, *args, auto=False, **options):
        if auto and os.environ.get("OST_AUTO_INSTALL") != "1":
            return
        try:
            if auto:
                self._wait()
            done = install.install()
        except (install.InstallError, OperationalError) as exc:
            if not auto:
                raise CommandError(str(exc)) from None
            self.stderr.write(f"Not installed: {exc}")
            return
        self.stdout.write("Installed: sign in at /scp/ with OST_USERNAME." if done else "Already installed; nothing changed.")

    def _wait(self, attempts: int = 60):
        for attempt in range(attempts):
            try:
                connection.ensure_connection()
                return
            except OperationalError:
                if attempt == attempts - 1:
                    raise
                time.sleep(2)
