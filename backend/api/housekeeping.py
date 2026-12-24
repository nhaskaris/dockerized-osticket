"""The rest of osTicket's cron.php (class.cron.php): the clean-up jobs that keep the database tidy.

  expired ticket locks, old system logs, old drafts, orphaned files, expired password-reset tokens,
  and the look for a newer release (class.updatecheck.php).

Not ported on purpose: PHP session clean-up (the sessions here are signed cookies, nothing is stored), OPTIMIZE TABLE
(InnoDB does not need it), and the plugin signals of the cron job (search
indexing belongs to the PHP search). The service health checks of Issues run here.
Every job is safe to repeat and to run next to the PHP cron.
"""

import json
import logging
import time
from datetime import timedelta

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from osticket.models import Attachment, Config, Draft, File, Lock, Syslog

from . import files, issues, syslog

log = logging.getLogger("api.housekeeping")
DRAFT_DAYS = 14  # Draft::cleanup(): drafts are kept for two weeks
ORPHAN_AGE = timedelta(days=1)
RELEASE_AGE = 43200  # the stored answer is asked for again after 12 hours
DATABASE_FILES = "D"  # File.bk: the file's bytes are in file_chunk (other backends hold them elsewhere)


def _core(key: str) -> str:
    return Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first() or ""


def expired_locks(now) -> int:
    """Lock::cleanup(): ticket locks whose time is up."""
    return Lock.objects.filter(expire__lt=now).delete()[0]


def purge_logs(now) -> int:
    """osTicket::purgeLogs(): system log entries older than the grace period (months; 0 keeps everything)."""
    months = _core("log_graceperiod")
    if not months.isdigit() or not int(months):
        return 0
    cutoff = now - timedelta(days=30.4375 * int(months))
    return Syslog.objects.filter(created__lte=cutoff).delete()[0]


def purge_drafts(now) -> int:
    """Draft::cleanup(): drafts untouched for 14 days, with their attachment rows, and attachment rows of drafts that
    are already gone."""
    cutoff = now - timedelta(days=DRAFT_DAYS)
    old = Draft.objects.filter(Q(updated__isnull=True, created__lt=cutoff) | Q(updated__lt=cutoff))
    ids = list(old.values_list("pk", flat=True))
    removed = 0
    if ids:
        removed += Attachment.objects.filter(type="D", object_id__in=ids).delete()[0]
        removed += Draft.objects.filter(pk__in=ids).delete()[0]
    gone = ~Exists(Draft.objects.filter(pk=OuterRef("object_id")))
    removed += Attachment.objects.filter(type="D", object_id__gt=0).filter(gone).delete()[0]
    return removed


def purge_reset_tokens(now) -> int:
    """ConfigItem::cleanPwResets(): password-reset tokens older than the reset window (minutes)."""
    window = _core("pw_reset_window")
    if not window.isdigit() or not int(window):
        return 0
    return Config.objects.filter(namespace="pwreset", updated__lt=now - timedelta(minutes=int(window))).delete()[0]


def purge_orphan_files(now) -> int:
    """AttachmentFile::deleteOrphans(): ticket files (ft T) nothing refers to any more, a day after they were made.
    A file whose storage cannot delete it now is left (and counted in the log), because deleting its row would leave
    the bytes behind for good."""
    orphans = File.objects.filter(ft="T", created__lt=now - ORPHAN_AGE).filter(
        ~Exists(Attachment.objects.filter(file_id=OuterRef("pk"))))
    gone = [f.pk for f in orphans.order_by("pk")[:500] if files.delete_content(f)]
    if kept := orphans.exclude(bk=DATABASE_FILES).exclude(pk__in=gone).count():
        log.warning("%s orphaned files are in a storage that is not available and were left alone", kept)
    return File.objects.filter(pk__in=gone).delete()[0] if gone else 0


def release_check(now) -> int:
    """UpdateCheck::onCron(): ask for the latest release, unless switched off or asked recently."""
    if _core("update_check") == "no":
        return 0
    try:
        checked = json.loads(_core("update_latest") or "{}").get("checked", 0)
    except (ValueError, AttributeError):
        checked = 0
    if time.time() - (checked or 0) < RELEASE_AGE:
        return 0
    from . import admin_system

    admin_system.check_for_release()
    return 0


# name -> (job, seconds between two runs when looping). PHP runs most on every 5-minute pass; the daily ones by chance.
JOBS = {
    "locks": (expired_locks, 300),
    "drafts": (purge_drafts, 3600),
    "reset-tokens": (purge_reset_tokens, 300),
    "logs": (purge_logs, 86400),
    "files": (purge_orphan_files, 3600),
    "release": (release_check, 3600),
    "checks": (lambda now: issues.run_due_checks(), 60),  # each service at most every 4 minutes
}


def run(names=None, now=None) -> dict[str, int]:
    """Run the named jobs (all by default) and return how many rows each removed. One failing job does not stop the others."""
    now = now or timezone.now()
    done = {}
    for name in names or JOBS:
        try:
            done[name] = JOBS[name][0](now)
        except Exception:  # noqa: BLE001
            log.exception("housekeeping job %s failed", name)
            syslog.warning("Clean-up job failed", f"The clean-up job '{name}' failed; see the backend log.")
            done[name] = -1
    return done
