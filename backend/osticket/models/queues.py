"""Ticket views (queues), their columns and sort orders."""

from django.db import models

from ..fields import LegacyForeignKey, reference
from .base import LegacyModel


class Queue(LegacyModel):
    """A ticket view (queue), saved search or custom view."""

    parent = LegacyForeignKey("self", db_column="parent_id")
    columns_id = models.PositiveIntegerField(blank=True, null=True)
    default_sort = reference("QueueSort", db_column="sort_id", null=True, blank=True)
    flags = models.PositiveIntegerField()
    staff = LegacyForeignKey("Staff", db_column="staff_id")
    sort = models.PositiveIntegerField()
    title = models.CharField(max_length=60, blank=True, null=True)
    config = models.TextField(blank=True, null=True)
    filter = models.CharField(max_length=64, blank=True, null=True)
    root = models.CharField(max_length=32, blank=True, null=True)
    path = models.CharField(max_length=80)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "queue"


class QueueColumn(LegacyModel):
    """A column that views can show."""

    flags = models.PositiveIntegerField()
    name = models.CharField(max_length=64)
    primary = models.CharField(max_length=64)
    secondary = models.CharField(max_length=64, blank=True, null=True)
    filter = models.CharField(max_length=32, blank=True, null=True)
    truncate = models.CharField(max_length=16, blank=True, null=True)
    annotations = models.TextField(blank=True, null=True)
    conditions = models.TextField(blank=True, null=True)
    extra = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "queue_column"


class QueueColumns(LegacyModel):
    """A column of a view, per agent."""

    pk = models.CompositePrimaryKey("queue", "column", "staff")
    queue = models.ForeignKey("Queue", on_delete=models.DO_NOTHING, db_constraint=False, db_column="queue_id", related_name="+")
    column = models.ForeignKey("QueueColumn", on_delete=models.DO_NOTHING, db_constraint=False, db_column="column_id", related_name="+")
    staff = models.ForeignKey("Staff", on_delete=models.DO_NOTHING, db_constraint=False, db_column="staff_id", related_name="+")
    bits = models.PositiveIntegerField()
    sort = models.PositiveIntegerField()
    heading = models.CharField(max_length=64, blank=True, null=True)
    width = models.PositiveIntegerField()

    class Meta(LegacyModel.Meta):
        db_table = "queue_columns"


class QueueConfig(LegacyModel):
    """Per-agent settings of a saved search."""

    pk = models.CompositePrimaryKey("queue", "staff")
    queue = models.ForeignKey("Queue", on_delete=models.DO_NOTHING, db_constraint=False, db_column="queue_id", related_name="+")
    staff = models.ForeignKey("Staff", on_delete=models.DO_NOTHING, db_constraint=False, db_column="staff_id", related_name="+")
    setting = models.TextField(blank=True, null=True)
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "queue_config"


class QueueExport(LegacyModel):
    """The columns a view exports."""

    queue = LegacyForeignKey("Queue", db_column="queue_id")
    path = models.CharField(max_length=64)
    heading = models.CharField(max_length=64, blank=True, null=True)
    sort = models.PositiveIntegerField()

    class Meta(LegacyModel.Meta):
        db_table = "queue_export"


class QueueSort(LegacyModel):
    """A sort order that views offer."""

    root = models.CharField(max_length=32, blank=True, null=True)
    name = models.CharField(max_length=64)
    columns = models.TextField(blank=True, null=True)
    updated = models.DateTimeField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "queue_sort"


class QueueSorts(LegacyModel):
    """The sort orders of a view."""

    pk = models.CompositePrimaryKey("queue", "queue_sort")
    queue = models.ForeignKey("Queue", on_delete=models.DO_NOTHING, db_constraint=False, db_column="queue_id", related_name="+")
    queue_sort = models.ForeignKey("QueueSort", on_delete=models.DO_NOTHING, db_constraint=False, db_column="sort_id", related_name="+")
    bits = models.PositiveIntegerField()
    sort = models.PositiveIntegerField()

    class Meta(LegacyModel.Meta):
        db_table = "queue_sorts"
