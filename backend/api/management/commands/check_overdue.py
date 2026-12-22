import time

from django.core.management.base import BaseCommand

from api import overdue


class Command(BaseCommand):
    help = "Flag open tickets and tasks that are past their due date as overdue and alert the staff (osTicket's cron job)."

    def add_arguments(self, parser):
        parser.add_argument("--loop", type=int, default=0, metavar="SECONDS", help="Keep running, once every SECONDS")

    def handle(self, *args, loop: int, **options):
        while True:
            if flagged := overdue.run():
                self.stdout.write(f"flagged {flagged} tickets overdue")
            if flagged := overdue.run_tasks():
                self.stdout.write(f"flagged {flagged} tasks overdue")
            if not loop:
                return
            time.sleep(loop)
