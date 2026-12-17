import time

from django.core.management.base import BaseCommand

from api.mail import fetch


class Command(BaseCommand):
    help = "Fetch e-mail from the active mailboxes and turn it into tickets and replies (osTicket's cron job)."

    def add_arguments(self, parser):
        parser.add_argument("--loop", type=int, default=0, metavar="SECONDS", help="Keep running, once every SECONDS")
        parser.add_argument("--force", action="store_true", help="Ignore the polling switch and the fetch frequency")

    def handle(self, *args, loop: int, force: bool, **options):
        while True:
            stats = fetch.run(force=force)
            if stats["messages"] or stats["errors"]:
                self.stdout.write(f"mailboxes {stats['accounts']}, messages {stats['messages']}, errors {stats['errors']}")
            if not loop:
                return
            time.sleep(loop)
