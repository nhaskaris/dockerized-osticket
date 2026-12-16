"""Settings, plugins, schedules, logs, sessions, keys and webhooks."""

from django.db import models

from ..fields import LegacyForeignKey
from .base import LegacyModel


class SearchIndex(LegacyModel):
    """osTicket's full-text search index (MySQL FULLTEXT)."""

    pk = models.CompositePrimaryKey("object_type", "object_id")
    object_type = models.CharField(max_length=8)
    object_id = models.PositiveIntegerField()
    title = models.TextField(blank=True, null=True)
    content = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "_search"


class ApiKey(LegacyModel):
    """An API key for the ticket-creation API; the key itself stays on the server."""

    isactive = models.IntegerField()
    ipaddr = models.CharField(max_length=64)
    apikey = models.CharField(max_length=255)
    can_create_tickets = models.PositiveIntegerField()
    can_reply_tickets = models.PositiveIntegerField()
    can_exec_cron = models.PositiveIntegerField()
    notes = models.TextField(blank=True, null=True)
    updated = models.DateTimeField()
    created = models.DateTimeField()
    expires = models.DateTimeField(blank=True, null=True)
    last_used = models.DateTimeField(blank=True, null=True)
    last_ip = models.CharField(max_length=64, blank=True, null=True)
    uses = models.PositiveIntegerField()
    extra_ips = models.TextField(blank=True, null=True)
    dept_ids = models.CharField(max_length=255, blank=True, null=True)
    topic_ids = models.CharField(max_length=255, blank=True, null=True)
    scopes = models.CharField(max_length=255, blank=True, null=True)
    rate_limit = models.PositiveIntegerField(blank=True, null=True)
    win_start = models.PositiveIntegerField()
    win_count = models.PositiveIntegerField()
    key_prefix = models.CharField(max_length=12, blank=True, null=True)
    old_key = models.CharField(max_length=255, blank=True, null=True)
    old_until = models.DateTimeField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "api_key"


class Config(LegacyModel):
    """Settings, by namespace and key."""

    namespace = models.CharField(max_length=64)
    key = models.CharField(max_length=64)
    value = models.TextField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "config"


class Plugin(LegacyModel):
    """An installed plugin."""

    name = models.CharField(max_length=255)
    install_path = models.CharField(max_length=60)
    isphar = models.IntegerField()
    isactive = models.IntegerField()
    version = models.CharField(max_length=64, blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    installed = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "plugin"


class PluginInstance(LegacyModel):
    """A configured instance of a plugin."""

    plugin = LegacyForeignKey("Plugin", db_column="plugin_id")
    flags = models.IntegerField()
    name = models.CharField(max_length=255)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "plugin_instance"


class Schedule(LegacyModel):
    """A business-hours schedule or a holiday calendar."""

    flags = models.PositiveIntegerField()
    name = models.CharField(max_length=255)
    timezone = models.CharField(max_length=64, blank=True, null=True)
    description = models.CharField(max_length=255)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "schedule"


class ScheduleEntry(LegacyModel):
    """One entry of a schedule."""

    schedule = LegacyForeignKey("Schedule", db_column="schedule_id")
    flags = models.PositiveIntegerField()
    sort = models.PositiveIntegerField()
    name = models.CharField(max_length=255)
    repeats = models.CharField(max_length=16)
    starts_on = models.DateField(blank=True, null=True)
    starts_at = models.TimeField(blank=True, null=True)
    ends_on = models.DateField(blank=True, null=True)
    ends_at = models.TimeField(blank=True, null=True)
    stops_on = models.DateTimeField(blank=True, null=True)
    day = models.IntegerField(blank=True, null=True)
    week = models.IntegerField(blank=True, null=True)
    month = models.IntegerField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "schedule_entry"


class Sequence(LegacyModel):
    """A number sequence (ticket, task, ... numbers)."""

    name = models.CharField(max_length=64, blank=True, null=True)
    flags = models.PositiveIntegerField(blank=True, null=True)
    next = models.PositiveBigIntegerField()
    increment = models.IntegerField(blank=True, null=True)
    padding = models.CharField(max_length=1, blank=True, null=True)
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "sequence"


class Session(LegacyModel):
    """A PHP session of the old panel; the new backend keeps its own."""

    session_id = models.CharField(primary_key=True, max_length=255)
    session_data = models.BinaryField(blank=True, null=True)
    session_expire = models.DateTimeField(blank=True, null=True)
    session_updated = models.DateTimeField(blank=True, null=True)
    user_id = models.CharField(max_length=16)
    user_ip = models.CharField(max_length=64)
    user_agent = models.CharField(max_length=255)

    class Meta(LegacyModel.Meta):
        db_table = "session"


class Syslog(LegacyModel):
    """The system log."""

    log_id = models.AutoField(primary_key=True)
    log_type = models.CharField(max_length=7)
    title = models.CharField(max_length=255)
    log = models.TextField()
    logger = models.CharField(max_length=64)
    ip_address = models.CharField(max_length=64)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "syslog"


class Translation(LegacyModel):
    """A stored translation of a text."""

    object_hash = models.CharField(max_length=16, blank=True, null=True)
    type = models.CharField(max_length=8, blank=True, null=True)
    flags = models.PositiveIntegerField()
    revision = models.PositiveIntegerField(blank=True, null=True)
    agent_id = models.PositiveIntegerField()
    lang = models.CharField(max_length=16)
    text = models.TextField()
    source_text = models.TextField(blank=True, null=True)
    updated = models.DateTimeField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "translation"


class Webhook(LegacyModel):
    """A configured webhook."""

    status = models.PositiveIntegerField()
    name = models.CharField(max_length=255)
    url = models.CharField(max_length=2048)
    method = models.CharField(max_length=8)
    headers = models.TextField(blank=True, null=True)
    timeout = models.PositiveIntegerField()
    topic_ids = models.TextField(blank=True, null=True)
    max_retries = models.PositiveIntegerField()
    event_new_ticket = models.PositiveIntegerField()
    event_ticket_closed = models.PositiveIntegerField()
    event_staff_reply = models.PositiveIntegerField()
    event_client_reply = models.PositiveIntegerField()
    event_staff_note = models.PositiveIntegerField()
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "webhook"


class WebhookDelivery(LegacyModel):
    """One attempt to deliver a webhook."""

    webhook = LegacyForeignKey("Webhook", db_column="webhook_id")
    event = models.CharField(max_length=64)
    ticket_id = models.PositiveIntegerField()
    payload = models.TextField()
    status = models.CharField(max_length=16)
    attempts = models.PositiveIntegerField()
    response_code = models.PositiveSmallIntegerField()
    last_error = models.CharField(max_length=255)
    next_attempt = models.DateTimeField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "webhook_delivery"
