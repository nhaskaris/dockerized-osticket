from django.core.management.base import BaseCommand, CommandError

from api import upgrade


class Command(BaseCommand):
    help = "Bring the database of an older osTicket (1.6 on) up to date. Back it up first: the steps cannot be undone."

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="I have a backup: change the database.")

    def handle(self, *args, yes=False, **options):
        try:
            if not upgrade.needed():
                self.stdout.write("The database is up to date.")
                return
            count = len(upgrade.path())
            if not yes:
                self.stdout.write(f"{count} upgrade steps to apply, then the tables are checked. Back up the database, then run this again with --yes.")
                return
            warnings = upgrade.upgrade(say=self.stdout.write)
        except upgrade.UpgradeError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write("Upgraded.")
        for warning in warnings:
            self.stderr.write(warning)
