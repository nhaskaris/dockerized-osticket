"""Tasks."""

from django.db import models

from ..fields import LegacyForeignKey
from .base import LegacyModel


class Task(LegacyModel):
    """A task, optionally attached to a ticket (object_id and object_type)."""

    object_id = models.IntegerField()
    object_type = models.CharField(max_length=1)
    number = models.CharField(max_length=20, blank=True, null=True)
    dept = LegacyForeignKey("Department", db_column="dept_id")
    staff = LegacyForeignKey("Staff", db_column="staff_id")
    team = LegacyForeignKey("Team", db_column="team_id")
    lock = LegacyForeignKey("Lock", db_column="lock_id")
    flags = models.PositiveIntegerField()
    duedate = models.DateTimeField(blank=True, null=True)
    closed = models.DateTimeField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "task"


class TaskCdata(LegacyModel):
    """Flat copy of a task's custom form values (the title)."""

    task = models.OneToOneField("Task", primary_key=True, on_delete=models.DO_NOTHING, db_constraint=False, db_column="task_id", related_name="+")
    title = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "task__cdata"
