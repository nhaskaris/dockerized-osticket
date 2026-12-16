"""The knowledge base, canned responses, drafts and pages."""

from django.db import models

from ..fields import LegacyForeignKey, reference
from .base import LegacyModel


class CannedResponse(LegacyModel):
    """A canned (ready-made) reply."""

    canned_id = models.AutoField(primary_key=True)
    dept = LegacyForeignKey("Department", db_column="dept_id")
    isenabled = models.PositiveIntegerField()
    title = models.CharField(max_length=255)
    response = models.TextField()
    lang = models.CharField(max_length=16)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "canned_response"


class Content(LegacyModel):
    """A page (landing, offline, thank-you, ... ) in each language."""

    isactive = models.PositiveIntegerField()
    type = models.CharField(max_length=32)
    name = models.CharField(max_length=255)
    body = models.TextField()
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "content"


class Draft(LegacyModel):
    """An unsent text an agent or user left in an editor."""

    staff = LegacyForeignKey("Staff", db_column="staff_id")
    namespace = models.CharField(max_length=32)
    body = models.TextField()
    extra = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "draft"


class Faq(LegacyModel):
    """A knowledgebase article."""

    faq_id = models.AutoField(primary_key=True)
    category = LegacyForeignKey("FaqCategory", db_column="category_id")
    ispublished = models.PositiveIntegerField()
    question = models.CharField(max_length=255)
    answer = models.TextField()
    keywords = models.TextField(blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "faq"


class FaqCategory(LegacyModel):
    """A knowledgebase category."""

    category_id = models.AutoField(primary_key=True)
    category_pid = reference("self", db_column="category_pid", null=True, blank=True)
    ispublic = models.PositiveIntegerField()
    name = models.CharField(max_length=125, blank=True, null=True)
    description = models.TextField()
    notes = models.TextField()
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "faq_category"


class FaqTopic(LegacyModel):
    """Which help topics an article is linked to."""

    pk = models.CompositePrimaryKey("faq", "topic")
    faq = models.ForeignKey("Faq", on_delete=models.DO_NOTHING, db_constraint=False, db_column="faq_id", related_name="+")
    topic = models.ForeignKey("HelpTopic", on_delete=models.DO_NOTHING, db_constraint=False, db_column="topic_id", related_name="+")

    class Meta(LegacyModel.Meta):
        db_table = "faq_topic"
