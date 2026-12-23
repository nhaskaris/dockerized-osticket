"""POST /api/tasks/cron: one round of the background jobs, for a site that runs them from outside."""

import logging

from django.http import HttpResponse

from .. import housekeeping, overdue, syslog, webhooks
from ..mail import fetch
from . import auth


class Cron(auth.KeyView):
    def post(self, request):
        auth.require(request, "cron")
        for job in (fetch.run, overdue.run, overdue.run_tasks, housekeeping.run, webhooks.process_retries):
            try:
                job()
            except Exception:  # one job failing must not stop the others
                logging.getLogger(__name__).exception("cron job %s failed", job.__name__)
        syslog.write("Debug", "Cron Job", f"Cron job executed [{auth.client_ip(request)}]", alert=False)
        return HttpResponse("Completed", content_type="text/plain; charset=utf-8")
