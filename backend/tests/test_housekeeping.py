from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from api import housekeeping
from osticket.models import Attachment, Config, Draft, File, FileChunk, Lock, Syslog
from tests import factories as f

pytestmark = pytest.mark.django_db
NOW = timezone.now()


def config(key, value, namespace="core", updated=None):
    return Config.objects.create(namespace=namespace, key=key, value=value, updated=updated or NOW)


def file(bk="D", ft="T", age=timedelta(days=2), name="a.txt"):
    return File.objects.create(ft=ft, bk=bk, type="text/plain", size=1, key=name, signature=name, name=name, created=NOW - age)


def test_expired_locks_go_and_live_ones_stay():
    staff = f.staff("ann", f.dept())
    old = Lock.objects.create(staff=staff, expire=NOW - timedelta(minutes=1), code="a", created=NOW)
    live = Lock.objects.create(staff=staff, expire=NOW + timedelta(minutes=5), code="b", created=NOW)
    assert housekeeping.run(["locks"]) == {"locks": 1}
    assert list(Lock.objects.values_list("pk", flat=True)) == [live.pk] and not Lock.objects.filter(pk=old.pk).exists()


def test_logs_older_than_the_grace_period_go_and_zero_keeps_everything():
    Syslog.objects.create(log_type="Error", title="old", log="", logger="", ip_address="", created=NOW - timedelta(days=100), updated=NOW)
    Syslog.objects.create(log_type="Error", title="new", log="", logger="", ip_address="", created=NOW - timedelta(days=10), updated=NOW)
    assert housekeeping.run(["logs"]) == {"logs": 0}  # no grace period configured: nothing is purged
    cfg = config("log_graceperiod", "0")
    assert housekeeping.run(["logs"]) == {"logs": 0}
    cfg.value = "2"
    cfg.save()
    assert housekeeping.run(["logs"]) == {"logs": 1}
    assert list(Syslog.objects.values_list("title", flat=True)) == ["new"]


def test_old_drafts_and_their_attachments_go_for_good():
    staff = f.staff("ann", f.dept())
    stale = Draft.objects.create(staff=staff, namespace="ticket.response", body="x", created=NOW - timedelta(days=20), updated=None)
    touched = Draft.objects.create(staff=staff, namespace="ticket.response", body="x", created=NOW - timedelta(days=20), updated=NOW - timedelta(days=3))
    old_touched = Draft.objects.create(staff=staff, namespace="ticket.response", body="x", created=NOW, updated=NOW - timedelta(days=15))
    kept = file(name="kept.txt")
    for draft in (stale, touched, old_touched):
        Attachment.objects.create(type="D", object_id=draft.pk, file=kept, inline=0)
    Attachment.objects.create(type="D", object_id=9999, file=kept, inline=0)  # left behind by an earlier run
    Attachment.objects.create(type="H", object_id=9999, file=kept, inline=0)  # a thread entry's: never touched
    housekeeping.run(["drafts"])
    assert list(Draft.objects.values_list("pk", flat=True)) == [touched.pk]
    assert sorted(Attachment.objects.values_list("type", "object_id")) == [("D", touched.pk), ("H", 9999)]


def test_reset_tokens_expire_after_the_window():
    config("pw_reset_window", "30")
    config("tok-old", "x", "pwreset", NOW - timedelta(minutes=31))
    config("tok-new", "x", "pwreset", NOW - timedelta(minutes=5))
    config("other", "x", "core", NOW - timedelta(days=5))
    housekeeping.run(["reset-tokens"])
    assert sorted(Config.objects.filter(namespace="pwreset").values_list("key", flat=True)) == ["tok-new"]
    assert Config.objects.filter(key="other").exists()


def test_only_unused_old_ticket_files_in_the_database_are_deleted():
    used, orphan, young = file(name="used"), file(name="orphan"), file(name="young", age=timedelta(hours=1))
    logo, elsewhere = file(ft="L", name="logo"), file(bk="F", name="elsewhere")
    Attachment.objects.create(type="H", object_id=1, file=used, inline=0)
    for chunked in (orphan, used):
        FileChunk.objects.create(file=chunked, chunk_id=0, filedata=b"x")
    assert housekeeping.run(["files"]) == {"files": 1}
    assert sorted(File.objects.values_list("name", flat=True)) == ["elsewhere", "logo", "used", "young"]
    assert FileChunk.objects.count() == 1 and FileChunk.objects.get().file_id == used.pk
    assert logo.pk and young.pk and elsewhere.pk


def test_one_failing_job_does_not_stop_the_others(monkeypatch):
    def boom(now):
        raise RuntimeError("nope")
    monkeypatch.setitem(housekeeping.JOBS, "locks", (boom, 1))
    config("log_graceperiod", "1")
    assert housekeeping.run(["locks", "logs"]) == {"locks": -1, "logs": 0}


def test_the_command_runs_once_names_what_it_did_and_refuses_unknown_jobs():
    staff = f.staff("ann", f.dept())
    Lock.objects.create(staff=staff, expire=NOW - timedelta(minutes=1), code="a", created=NOW)
    out = StringIO()
    call_command("housekeeping", stdout=out)
    assert "locks: removed 1" in out.getvalue()
    with pytest.raises(CommandError):
        call_command("housekeeping", "nonsense")
