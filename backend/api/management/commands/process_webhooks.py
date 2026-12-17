import time

from django.core.management.base import BaseCommand

from api import webhooks


class Command(BaseCommand):
    help = "Retry pending webhook deliveries and delete old finished ones."

    def add_arguments(self, parser):
        parser.add_argument("--loop", type=int, default=0, help="keep running, waiting this many seconds between runs")

    def handle(self, *args, **options):
        while True:
            self.stdout.write(f"retried {webhooks.process_retries()} deliveries")
            if not options["loop"]:
                return
            time.sleep(options["loop"])
