"""Who: end users, their organizations, agents, teams, roles and departments."""

from django.db import models

from ..fields import LegacyForeignKey, reference
from .base import LegacyModel


class Organization(LegacyModel):
    name = models.CharField(max_length=128)
    manager = models.CharField(max_length=16)
    status = models.PositiveIntegerField()
    domain = models.CharField(max_length=256)
    extra = models.TextField(blank=True, null=True)
    created = models.DateTimeField(blank=True, null=True)
    updated = models.DateTimeField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "organization"


class User(LegacyModel):
    """An end user (the person who opens tickets)."""

    org = LegacyForeignKey(Organization, db_column="org_id")
    default_email = LegacyForeignKey("UserEmail", db_column="default_email_id")
    status = models.PositiveIntegerField()
    name = models.CharField(max_length=128)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "user"


class UserEmail(LegacyModel):
    user = LegacyForeignKey(User, related_name="emails")
    flags = models.PositiveIntegerField()
    address = models.CharField(max_length=255, unique=True)

    class Meta(LegacyModel.Meta):
        db_table = "user_email"


class UserAccount(LegacyModel):
    """The sign-in of a registered end user. `passwd` is a hash and never leaves the server."""

    user = LegacyForeignKey(User, related_name="accounts")
    status = models.PositiveIntegerField()
    timezone = models.CharField(max_length=64, blank=True, null=True)
    lang = models.CharField(max_length=16, blank=True, null=True)
    username = models.CharField(max_length=64, blank=True, null=True, unique=True)
    passwd = models.CharField(max_length=128, blank=True, null=True)
    backend = models.CharField(max_length=32, blank=True, null=True)
    extra = models.TextField(blank=True, null=True)
    registered = models.DateTimeField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "user_account"


class Role(LegacyModel):
    flags = models.PositiveIntegerField()
    name = models.CharField(max_length=64, blank=True, null=True, unique=True)
    permissions = models.TextField(blank=True, null=True)  # JSON object permission -> 1
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "role"


class Department(LegacyModel):
    pid = reference("self", db_column="pid", null=True, blank=True)
    tpl = LegacyForeignKey("EmailTemplateGroup", db_column="tpl_id")
    sla = LegacyForeignKey("Sla", db_column="sla_id")
    schedule = LegacyForeignKey("Schedule", db_column="schedule_id")
    email = LegacyForeignKey("Email", db_column="email_id")
    autoresp_email = LegacyForeignKey("Email", db_column="autoresp_email_id")
    manager = LegacyForeignKey("Staff", db_column="manager_id")
    flags = models.PositiveIntegerField()
    name = models.CharField(max_length=128)
    signature = models.TextField()
    ispublic = models.PositiveIntegerField()
    group_membership = models.IntegerField()
    ticket_auto_response = models.IntegerField()
    message_auto_response = models.IntegerField()
    path = models.CharField(max_length=128)
    updated = models.DateTimeField()
    created = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "department"


class Staff(LegacyModel):
    """An agent or administrator. `passwd` is a hash and never leaves the server."""

    staff_id = models.AutoField(primary_key=True)
    dept = LegacyForeignKey(Department, db_column="dept_id")
    role = LegacyForeignKey(Role, db_column="role_id")
    username = models.CharField(max_length=32, unique=True)
    firstname = models.CharField(max_length=32, blank=True, null=True)
    lastname = models.CharField(max_length=32, blank=True, null=True)
    passwd = models.CharField(max_length=128, blank=True, null=True)
    backend = models.CharField(max_length=32, blank=True, null=True)
    email = models.CharField(max_length=255, blank=True, null=True)
    phone = models.CharField(max_length=24)
    phone_ext = models.CharField(max_length=6, blank=True, null=True)
    mobile = models.CharField(max_length=24)
    signature = models.TextField()
    lang = models.CharField(max_length=16, blank=True, null=True)
    timezone = models.CharField(max_length=64, blank=True, null=True)
    locale = models.CharField(max_length=16, blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    isactive = models.BooleanField()
    isadmin = models.BooleanField()
    isvisible = models.BooleanField()
    onvacation = models.BooleanField()
    assigned_only = models.BooleanField()
    show_assigned_tickets = models.BooleanField()
    change_passwd = models.BooleanField()
    max_page_size = models.PositiveIntegerField()
    auto_refresh_rate = models.PositiveIntegerField()
    default_signature_type = models.CharField(max_length=4)
    default_paper_size = models.CharField(max_length=6)
    extra = models.TextField(blank=True, null=True)
    permissions = models.TextField(blank=True, null=True)  # JSON object permission -> 1
    created = models.DateTimeField()
    lastlogin = models.DateTimeField(blank=True, null=True)
    passwdreset = models.DateTimeField(blank=True, null=True)
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "staff"


class StaffDeptAccess(LegacyModel):
    """The extra departments an agent can reach, each with its own role."""

    pk = models.CompositePrimaryKey("staff", "dept")
    staff = models.ForeignKey(Staff, on_delete=models.DO_NOTHING, db_constraint=False, db_column="staff_id",
        related_name="dept_access")
    dept = models.ForeignKey(Department, on_delete=models.DO_NOTHING, db_constraint=False, db_column="dept_id",
        related_name="+")
    role = LegacyForeignKey(Role, db_column="role_id")
    flags = models.PositiveIntegerField()

    class Meta(LegacyModel.Meta):
        db_table = "staff_dept_access"


class Team(LegacyModel):
    team_id = models.AutoField(primary_key=True)
    lead = LegacyForeignKey(Staff, db_column="lead_id")
    flags = models.PositiveIntegerField()
    name = models.CharField(max_length=125, unique=True)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "team"


class TeamMember(LegacyModel):
    pk = models.CompositePrimaryKey("team", "staff")
    team = models.ForeignKey(Team, on_delete=models.DO_NOTHING, db_constraint=False, db_column="team_id",
        related_name="members")
    staff = models.ForeignKey(Staff, on_delete=models.DO_NOTHING, db_constraint=False, db_column="staff_id",
        related_name="team_memberships")
    flags = models.PositiveIntegerField()

    class Meta(LegacyModel.Meta):
        db_table = "team_member"


class Group(LegacyModel):
    """Pre-1.7 agent groups; kept by osTicket for old installs."""

    role = LegacyForeignKey("Role", db_column="role_id")
    flags = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "group"


class Note(LegacyModel):
    """An internal note on an end user or an organization."""

    pid = models.PositiveIntegerField(blank=True, null=True)
    staff = LegacyForeignKey("Staff", db_column="staff_id")
    ext_id = models.CharField(max_length=10, blank=True, null=True)
    body = models.TextField(blank=True, null=True)
    status = models.PositiveIntegerField()
    sort = models.PositiveIntegerField()
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "note"


class OrganizationCdata(LegacyModel):
    """Flat copy of an organization's custom form values."""

    org = models.OneToOneField("Organization", primary_key=True, on_delete=models.DO_NOTHING, db_constraint=False, db_column="org_id", related_name="+")
    name = models.TextField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    phone = models.TextField(blank=True, null=True)
    website = models.TextField(blank=True, null=True)
    notes = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "organization__cdata"


class UserCdata(LegacyModel):
    """Flat copy of an end user's custom form values."""

    user = models.OneToOneField("User", primary_key=True, on_delete=models.DO_NOTHING, db_constraint=False, db_column="user_id", related_name="+")
    email = models.TextField(blank=True, null=True)
    name = models.TextField(blank=True, null=True)
    phone = models.TextField(blank=True, null=True)
    notes = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "user__cdata"
