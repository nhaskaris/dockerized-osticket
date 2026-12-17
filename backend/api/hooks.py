import logging

from django.db import transaction

log = logging.getLogger("api.hooks")


def after_commit(job) -> None:
    def run():
        try:
            job()
        except Exception:  # noqa: BLE001 - a failed notification must never undo or hide the action
            log.exception("deferred notification failed")

    transaction.on_commit(run)
