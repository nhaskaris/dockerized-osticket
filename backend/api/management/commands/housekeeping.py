import time

from django.core.management.base import BaseCommand, CommandError

from api import housekeeping


class Command(BaseCommand):
    help = ("osTicket's clean-up cron jobs: expired ticket locks, old system logs, old drafts, orphaned files and expired "
            "password-reset tokens. With --loop each job runs at its own pace (locks and tokens 5 minutes, drafts and files "
            "an hour, logs a day).")

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="keep running")
        parser.add_argument("jobs", nargs="*", help=f"only these jobs ({', '.join(housekeeping.JOBS)})")

    def handle(self, *args, jobs, loop: bool, **options):
        if unknown := [j for j in jobs if j not in housekeeping.JOBS]:
            raise CommandError(f"unknown job: {', '.join(unknown)}")
        names = jobs or list(housekeeping.JOBS)
        next_run = dict.fromkeys(names, 0.0)
        while True:
            due = [n for n in names if next_run[n] <= time.monotonic()]
            for name, removed in housekeeping.run(due).items():
                next_run[name] = time.monotonic() + housekeeping.JOBS[name][1]
                if removed:
                    self.stdout.write(f"{name}: {'failed' if removed < 0 else f'removed {removed}'}")
            if not loop:
                return
            time.sleep(max(1, min(next_run.values()) - time.monotonic()))
