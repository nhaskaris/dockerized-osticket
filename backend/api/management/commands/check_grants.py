from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection

from api import grants


class Command(BaseCommand):
    help = ("Check that the database user can do everything the backend does, and say which GRANT statements are missing. "
            "With --sql, print every GRANT (safe to run again) instead, to apply as the database root user.")

    def add_arguments(self, parser):
        parser.add_argument("--sql", action="store_true", help="Print all the GRANT statements the backend needs")
        parser.add_argument("--host", default="%", help="Host part of the database account for --sql (default %%)")
        parser.add_argument("--warn", action="store_true", help="Only say what is missing; never fail (for start-up)")

    def handle(self, *args, sql: bool, host: str, warn: bool, **options):
        database = connection.settings_dict["NAME"]
        user = connection.settings_dict["USER"]
        prefix = settings.OST_TABLE_PREFIX
        if sql:
            self.stdout.write("\n".join(grants.statements(grants.needs(), database, prefix, user, host)))
            return
        try:
            with connection.cursor() as cursor:
                cursor.execute("SHOW GRANTS FOR CURRENT_USER")
                lines = [row[0] for row in cursor.fetchall()]
                cursor.execute("SELECT CURRENT_USER()")
                current = cursor.fetchone()[0]
        except Exception as exc:  # noqa: BLE001 - at start-up the database may not be up yet
            self.stderr.write(f"Could not read the grants of the database user: {exc}")
            if warn:
                return
            raise SystemExit(2) from exc
        absent = grants.missing(grants.parse(lines, database, prefix))
        if not absent:
            self.stdout.write(f"All {len(grants.needs())} grants the backend needs are in place for {current}.")
            return
        who, _, at = current.rpartition("@")
        self.stderr.write(f"The database user {current} lacks {len(absent)} grant(s) the backend needs. Some features will fail "
                          "until a database admin runs (for all of them at once: tools/apply-grants.sh):")
        self.stderr.write("\n".join(grants.statements(absent, database, prefix, who, at)))
        if not warn:
            raise SystemExit(1)
