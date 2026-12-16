from django.db import models


class LegacyModel(models.Model):
    """Base of every model of an existing osTicket table: Django never creates or alters these tables."""

    class Meta:
        abstract = True
        managed = False
