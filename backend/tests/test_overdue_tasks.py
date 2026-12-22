from datetime import timedelta

import pytest
from django.utils import timezone

from api import overdue
from osticket.models import Task
from tests import factories as f

pytestmark = pytest.mark.django_db


def test_late_open_tasks_are_flagged_once_and_old_ones_without_mail(monkeypatch, django_capture_on_commit_callbacks):
    support = f.dept("Support")
    now = timezone.now()
    mailed = []
    monkeypatch.setattr("api.mail.task_alerts.overdue", lambda task, actor: mailed.append(task.number))

    def task(number, due, flags=0x1):
        return Task.objects.create(object_id=0, object_type="", number=number, dept=support, staff=None, team=None,
                                   lock=None, flags=flags, duedate=due, closed=None, created=now, updated=now)

    task("new", now - timedelta(minutes=5))
    task("old", now - timedelta(days=30))
    task("later", now + timedelta(days=1))
    task("closed", now - timedelta(minutes=5), flags=0)
    with django_capture_on_commit_callbacks(execute=True):
        assert overdue.run_tasks() == 2
        assert overdue.run_tasks() == 0
    assert mailed == ["new"]
    assert sorted(Task.objects.filter(flags=0x3).values_list("number", flat=True)) == ["new", "old"]
