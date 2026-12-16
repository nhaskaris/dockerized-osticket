"""osTicket's tables carry a configurable prefix (ost_ by default; migrate-to-docker.sh keeps whatever the old site
used). The models name their tables without it, and this adds the prefix from the OST_TABLE_PREFIX setting."""

from django.conf import settings
from django.db.models.signals import class_prepared
from django.dispatch import receiver


@receiver(class_prepared)
def add_table_prefix(sender, **kwargs):
    meta = sender._meta
    if meta.app_label != "osticket" or getattr(meta, "_prefixed", False):
        return
    prefix = getattr(settings, "OST_TABLE_PREFIX", "ost_")
    meta.db_table = prefix + meta.db_table
    meta._prefixed = True
