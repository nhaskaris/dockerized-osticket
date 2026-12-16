"""The ticket flow: tickets, their statuses and priorities, threads and their entries, locks."""

from django.db import models
from django.utils.functional import cached_property

from ..fields import LegacyForeignKey, reference
from .base import LegacyModel
from .people import Department, Staff, Team, User, UserEmail


class TicketStatus(LegacyModel):
    name = models.CharField(max_length=60, unique=True)
    state = models.CharField(max_length=16, blank=True, null=True)  # open, closed, archived, deleted
    mode = models.PositiveIntegerField()
    flags = models.PositiveIntegerField()
    sort = models.PositiveIntegerField()
    properties = models.TextField()
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "ticket_status"


class TicketPriority(LegacyModel):
    priority_id = models.AutoField(primary_key=True)
    priority = models.CharField(max_length=60, unique=True)
    priority_desc = models.CharField(max_length=30)
    priority_color = models.CharField(max_length=7)
    priority_urgency = models.PositiveIntegerField()
    ispublic = models.IntegerField()

    class Meta(LegacyModel.Meta):
        db_table = "ticket_priority"


class Sla(LegacyModel):
    schedule = LegacyForeignKey("Schedule", db_column="schedule_id")
    flags = models.PositiveIntegerField()
    grace_period = models.PositiveIntegerField()
    name = models.CharField(max_length=64, unique=True)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "sla"


class HelpTopic(LegacyModel):
    topic_id = models.AutoField(primary_key=True)
    topic_pid = LegacyForeignKey("self", db_column="topic_pid")  # the parent topic
    ispublic = models.PositiveIntegerField()
    noautoresp = models.PositiveIntegerField()
    flags = models.PositiveIntegerField(blank=True, null=True)
    status = LegacyForeignKey(TicketStatus, db_column="status_id")
    priority = LegacyForeignKey(TicketPriority, db_column="priority_id")
    dept = LegacyForeignKey(Department, db_column="dept_id")
    staff = LegacyForeignKey(Staff, db_column="staff_id")
    team = LegacyForeignKey(Team, db_column="team_id")
    sla = LegacyForeignKey(Sla, db_column="sla_id")
    page = LegacyForeignKey("Content", db_column="page_id")
    sequence = LegacyForeignKey("Sequence", db_column="sequence_id")
    sort = models.PositiveIntegerField()
    topic = models.CharField(max_length=128)
    number_format = models.CharField(max_length=32, blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    not_selectable = models.PositiveIntegerField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "help_topic"


class Lock(LegacyModel):
    """The edit lock an agent holds on a ticket while working on it."""

    lock_id = models.AutoField(primary_key=True)
    staff = LegacyForeignKey(Staff, db_column="staff_id")
    expire = models.DateTimeField(blank=True, null=True)
    code = models.CharField(max_length=20, blank=True, null=True)
    created = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "lock"


class Ticket(LegacyModel):
    SOURCES = [("Web", "Web"), ("Email", "Email"), ("Phone", "Phone"), ("API", "API"), ("Other", "Other")]

    ticket_id = models.AutoField(primary_key=True)
    ticket_pid = reference("self", db_column="ticket_pid", null=True, blank=True)  # the ticket this was merged into
    number = models.CharField(max_length=20, blank=True, null=True)
    user = LegacyForeignKey(User, db_column="user_id")
    user_email = LegacyForeignKey(UserEmail, db_column="user_email_id")
    status = LegacyForeignKey(TicketStatus, db_column="status_id")
    dept = LegacyForeignKey(Department, db_column="dept_id")
    sla = LegacyForeignKey(Sla, db_column="sla_id")
    topic = LegacyForeignKey(HelpTopic, db_column="topic_id")
    staff = LegacyForeignKey(Staff, db_column="staff_id")  # the assigned agent
    team = LegacyForeignKey(Team, db_column="team_id")  # the assigned team
    email = LegacyForeignKey("Email", db_column="email_id")
    lock = LegacyForeignKey(Lock, db_column="lock_id")
    flags = models.PositiveIntegerField()
    sort = models.PositiveIntegerField()
    ip_address = models.CharField(max_length=64)
    source = models.CharField(max_length=5, choices=SOURCES)
    source_extra = models.CharField(max_length=40, blank=True, null=True)
    isoverdue = models.BooleanField()
    isanswered = models.BooleanField()
    duedate = models.DateTimeField(blank=True, null=True)
    est_duedate = models.DateTimeField(blank=True, null=True)
    reopened = models.DateTimeField(blank=True, null=True)
    closed = models.DateTimeField(blank=True, null=True)
    lastupdate = models.DateTimeField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "ticket"

    @cached_property
    def thread(self):
        """The conversation of this ticket (the thread table points at it with object_type 'T')."""
        return Thread.objects.filter(object_id=self.pk, object_type=Thread.TICKET).first()


class TicketCdata(LegacyModel):
    """The custom-form values osTicket copies into a flat table for fast lists: the subject and the priority (as
    the priority id, in text). Forms with more fields add more columns here; those are not modelled."""

    ticket = models.OneToOneField(Ticket, primary_key=True, on_delete=models.DO_NOTHING, db_constraint=False,
                                  db_column="ticket_id", related_name="cdata")
    subject = models.TextField(blank=True, null=True)
    priority = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "ticket__cdata"


class Thread(LegacyModel):
    """A conversation, owned by a ticket ('T') or a task ('A') through object_id and object_type."""

    TICKET = "T"
    TASK = "A"

    object_id = models.PositiveIntegerField()
    object_type = models.CharField(max_length=1)
    extra = models.TextField(blank=True, null=True)
    lastresponse = models.DateTimeField(blank=True, null=True)
    lastmessage = models.DateTimeField(blank=True, null=True)
    created = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "thread"


class ThreadEntry(LegacyModel):
    """One message, agent response or internal note of a thread."""

    MESSAGE = "M"  # from the end user
    RESPONSE = "R"  # from an agent
    NOTE = "N"  # internal

    pid = LegacyForeignKey("self", db_column="pid")  # the entry this one answers
    thread = LegacyForeignKey(Thread, related_name="entries")
    staff = LegacyForeignKey(Staff, db_column="staff_id")
    user = LegacyForeignKey(User, db_column="user_id")
    type = models.CharField(max_length=1)
    flags = models.PositiveIntegerField()
    poster = models.CharField(max_length=128)
    editor = models.PositiveIntegerField(blank=True, null=True)
    editor_type = models.CharField(max_length=1, blank=True, null=True)
    source = models.CharField(max_length=32)
    title = models.CharField(max_length=255, blank=True, null=True)
    body = models.TextField()
    format = models.CharField(max_length=16)
    ip_address = models.CharField(max_length=64)
    extra = models.TextField(blank=True, null=True)
    recipients = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "thread_entry"


class ThreadEntryEmail(LegacyModel):
    thread_entry = models.ForeignKey(ThreadEntry, on_delete=models.DO_NOTHING, db_constraint=False,
                                     related_name="emails")
    email = reference("Email", db_column="email_id", null=True, blank=True)
    mid = models.CharField(max_length=255)
    headers = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "thread_entry_email"


class Event(LegacyModel):
    """The kinds of thing that can happen to a ticket (created, assigned, closed ...)."""

    name = models.CharField(max_length=60, unique=True)
    description = models.CharField(max_length=60, blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "event"


class ThreadEvent(LegacyModel):
    """What happened in a thread: the timeline shown under a ticket."""

    thread = LegacyForeignKey(Thread, related_name="events")
    thread_type = models.CharField(max_length=1)
    event = reference(Event, db_column="event_id", null=True, blank=True)
    staff = LegacyForeignKey(Staff, db_column="staff_id")
    team = LegacyForeignKey(Team, db_column="team_id")
    dept = LegacyForeignKey(Department, db_column="dept_id")
    topic = LegacyForeignKey(HelpTopic, db_column="topic_id")
    data = models.CharField(max_length=1024, blank=True, null=True)  # encoded differences
    username = models.CharField(max_length=128)
    uid = models.PositiveIntegerField(blank=True, null=True)
    uid_type = models.CharField(max_length=1)
    annulled = models.PositiveIntegerField()
    timestamp = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "thread_event"


class ThreadReferral(LegacyModel):
    thread = LegacyForeignKey(Thread, related_name="referrals")
    object_id = models.PositiveIntegerField()
    object_type = models.CharField(max_length=1)
    created = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "thread_referral"


class ThreadCollaborator(LegacyModel):
    flags = models.PositiveIntegerField()
    thread = models.ForeignKey(Thread, on_delete=models.DO_NOTHING, db_constraint=False,
                               related_name="collaborators")
    user = LegacyForeignKey(User, related_name="+")
    role = models.CharField(max_length=1)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "thread_collaborator"


class ThreadEntryMerge(LegacyModel):
    """Which ticket a merged thread entry came from."""

    thread_entry = LegacyForeignKey("ThreadEntry", db_column="thread_entry_id")
    data = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "thread_entry_merge"
