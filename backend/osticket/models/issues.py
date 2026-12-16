"""The system-status issues of the status page (a fork addition)."""

from django.db import models

from ..fields import LegacyForeignKey
from .base import LegacyModel


class Issue(LegacyModel):
    """A system-status issue shown on the status page."""

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, null=True)
    severity = models.CharField(max_length=16)
    stage = models.CharField(max_length=16)
    staff = LegacyForeignKey("Staff", db_column="staff_id")
    created = models.DateTimeField()
    updated = models.DateTimeField()
    resolved = models.DateTimeField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "issue"


class IssueService(LegacyModel):
    """A service an issue can affect."""

    pk = models.CompositePrimaryKey("issue", "service")
    issue = models.ForeignKey("Issue", on_delete=models.DO_NOTHING, db_constraint=False, db_column="issue_id", related_name="+")
    service = models.ForeignKey("Service", on_delete=models.DO_NOTHING, db_constraint=False, db_column="service_id", related_name="+")

    class Meta(LegacyModel.Meta):
        db_table = "issue_service"


class IssueSubscriber(LegacyModel):
    """A person subscribed to updates of an issue."""

    email = models.CharField(max_length=255)
    issue = LegacyForeignKey("Issue", db_column="issue_id")
    service = LegacyForeignKey("Service", db_column="service_id")
    token = models.CharField(max_length=32)
    confirmed = models.IntegerField()
    created = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "issue_subscriber"


class IssueUpdate(LegacyModel):
    """One update posted on an issue."""

    issue = LegacyForeignKey("Issue", db_column="issue_id")
    staff = LegacyForeignKey("Staff", db_column="staff_id")
    body = models.TextField()
    is_public = models.IntegerField()
    stage = models.CharField(max_length=16, blank=True, null=True)
    created = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "issue_update"


class Service(LegacyModel):
    """A monitored service."""

    name = models.CharField(max_length=120)
    description = models.CharField(max_length=255)
    state = models.CharField(max_length=16)
    sort = models.IntegerField()
    updated = models.DateTimeField()
    check_type = models.CharField(max_length=12)
    check_target = models.CharField(max_length=255)
    check_expect = models.CharField(max_length=16)
    check_token = models.CharField(max_length=32)
    check_auto = models.IntegerField()
    auto_state = models.IntegerField()
    check_ok = models.IntegerField(blank=True, null=True)
    check_fails = models.PositiveIntegerField()
    check_msg = models.CharField(max_length=255)
    check_last = models.DateTimeField(blank=True, null=True)
    last_beat = models.DateTimeField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "service"
