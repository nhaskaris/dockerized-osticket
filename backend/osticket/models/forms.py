from django.db import models

from ..fields import LegacyForeignKey, reference
from .base import LegacyModel


class Form(LegacyModel):
    pid = reference("self", db_column="pid", null=True, blank=True)
    type = models.CharField(max_length=8)
    flags = models.PositiveIntegerField()
    title = models.CharField(max_length=255)
    instructions = models.CharField(max_length=512, blank=True, null=True)
    name = models.CharField(max_length=64)
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "form"


class FormField(LegacyModel):
    form = LegacyForeignKey(Form, related_name="fields")
    flags = models.PositiveIntegerField(blank=True, null=True)
    type = models.CharField(max_length=255)
    label = models.CharField(max_length=255)
    name = models.CharField(max_length=64)
    configuration = models.TextField(blank=True, null=True)
    sort = models.PositiveIntegerField()
    hint = models.CharField(max_length=512, blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "form_field"


class FormEntry(LegacyModel):
    form = LegacyForeignKey(Form, related_name="entries")
    object_id = models.PositiveIntegerField(blank=True, null=True)
    object_type = models.CharField(max_length=1)
    sort = models.PositiveIntegerField()
    extra = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "form_entry"


class FormEntryValue(LegacyModel):
    pk = models.CompositePrimaryKey("entry", "field")
    entry = models.ForeignKey(FormEntry, on_delete=models.DO_NOTHING, db_constraint=False, db_column="entry_id",
        related_name="values")
    field = models.ForeignKey(FormField, on_delete=models.DO_NOTHING, db_constraint=False, db_column="field_id",
        related_name="+")
    value = models.TextField(blank=True, null=True)
    value_id = models.IntegerField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "form_entry_values"


class File(LegacyModel):
    ft = models.CharField(max_length=1)
    bk = models.CharField(max_length=1)
    type = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField()
    key = models.CharField(max_length=86)
    signature = models.CharField(max_length=86)
    name = models.CharField(max_length=255)
    attrs = models.CharField(max_length=255, blank=True, null=True)
    created = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "file"


class Attachment(LegacyModel):
    object_id = models.PositiveIntegerField()
    type = models.CharField(max_length=1)
    file = LegacyForeignKey(File, related_name="attachments")
    name = models.CharField(max_length=255, blank=True, null=True)
    inline = models.PositiveIntegerField()
    lang = models.CharField(max_length=16, blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "attachment"


class FileChunk(LegacyModel):
    pk = models.CompositePrimaryKey("file", "chunk_id")
    file = models.ForeignKey("File", on_delete=models.DO_NOTHING, db_constraint=False, db_column="file_id", related_name="+")
    chunk_id = models.IntegerField()
    filedata = models.BinaryField()

    class Meta(LegacyModel.Meta):
        db_table = "file_chunk"


class HelpTopicForm(LegacyModel):
    topic = LegacyForeignKey("HelpTopic", db_column="topic_id")
    form = LegacyForeignKey("Form", db_column="form_id")
    sort = models.PositiveIntegerField()
    extra = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "help_topic_form"


class List(LegacyModel):
    name = models.CharField(max_length=255)
    name_plural = models.CharField(max_length=255, blank=True, null=True)
    sort_mode = models.CharField(max_length=7)
    masks = models.PositiveIntegerField()
    type = models.CharField(max_length=16, blank=True, null=True)
    configuration = models.TextField()
    notes = models.TextField(blank=True, null=True)
    created = models.DateTimeField()
    updated = models.DateTimeField()

    class Meta(LegacyModel.Meta):
        db_table = "list"


class ListItem(LegacyModel):
    list = reference("List", db_column="list_id", null=True, blank=True)
    status = models.PositiveIntegerField()
    value = models.CharField(max_length=255)
    extra = models.CharField(max_length=255, blank=True, null=True)
    sort = models.IntegerField()
    properties = models.TextField(blank=True, null=True)

    class Meta(LegacyModel.Meta):
        db_table = "list_items"
