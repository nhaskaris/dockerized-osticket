"""Email addresses, templates and ticket filters."""

from django.db import models

from ..fields import LegacyForeignKey
from .base import LegacyModel


class Email(LegacyModel):
    """An email address the help desk sends from or fetches mail at."""

    email_id = models.AutoField(primary_key=True)
    noautoresp = models.PositiveIntegerField()
    priority = LegacyForeignKey("TicketPriority", db_column="priority_id")
    dept = LegacyForeignKey("Department", db_column="dept_id")
    topic = LegacyForeignKey("HelpTopic", db_column="topic_id")
    email = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "email"


class EmailAccount(LegacyModel):
    """The mailbox and SMTP credentials of an address; secrets stay on the server."""

    email = LegacyForeignKey("Email", db_column="email_id")
    type = models.CharField(max_length=7)
    auth_bk = models.CharField(max_length=128)
    auth_id = models.CharField(max_length=16, blank=True, null=True)
    active = models.PositiveIntegerField()
    host = models.CharField(max_length=128)
    port = models.IntegerField()
    folder = models.CharField(max_length=255, blank=True, null=True)
    protocol = models.CharField(max_length=5)
    encryption = models.CharField(max_length=4)
    fetchfreq = models.PositiveIntegerField()
    fetchmax = models.PositiveIntegerField(blank=True, null=True)
    postfetch = models.CharField(max_length=7)
    archivefolder = models.CharField(max_length=255, blank=True, null=True)
    allow_spoofing = models.PositiveIntegerField(blank=True, null=True)
    num_errors = models.PositiveIntegerField()
    last_error_msg = models.TextField(blank=True, null=True)
    last_error = models.DateTimeField(blank=True, null=True)
    last_activity = models.DateTimeField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "email_account"


class EmailTemplate(LegacyModel):
    """One notice or alert text of a template set."""

    tpl = LegacyForeignKey("EmailTemplateGroup", db_column="tpl_id")
    code_name = models.CharField(max_length=32)
    subject = models.CharField(max_length=255)
    body = models.TextField()
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "email_template"


class EmailTemplateGroup(LegacyModel):
    """A set of email templates (one language or style)."""

    tpl_id = models.AutoField(primary_key=True)
    isactive = models.PositiveIntegerField()
    name = models.CharField(max_length=32)
    lang = models.CharField(max_length=16)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "email_template_group"


class Filter(LegacyModel):
    """A ticket filter: rules that route or reject new tickets."""

    execorder = models.PositiveIntegerField()
    isactive = models.PositiveIntegerField()
    flags = models.PositiveIntegerField(blank=True, null=True)
    status = models.PositiveIntegerField()
    match_all_rules = models.PositiveIntegerField()
    stop_onmatch = models.PositiveIntegerField()
    target = models.CharField(max_length=5)
    email = LegacyForeignKey("Email", db_column="email_id")
    name = models.CharField(max_length=32)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "filter"


class FilterAction(LegacyModel):
    """One thing a ticket filter does."""

    filter = LegacyForeignKey("Filter", db_column="filter_id")
    sort = models.PositiveIntegerField()
    type = models.CharField(max_length=24)
    configuration = models.TextField(blank=True, null=True)
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "filter_action"


class FilterRule(LegacyModel):
    """One condition of a ticket filter."""

    filter = LegacyForeignKey("Filter", db_column="filter_id")
    what = models.CharField(max_length=32)
    how = models.CharField(max_length=10)
    val = models.CharField(max_length=255)
    isactive = models.PositiveIntegerField()
    notes = models.TextField()
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "filter_rule"
