"""Which entries of a conversation are shown: an edited entry's earlier versions stay in the table, flagged hidden."""

from django.db.models import F

from osticket.models import ThreadEntry

EDITED, HIDDEN, GUARDED, RESENT = 0x2, 0x4, 0x8, 0x10
REPLY_ALL, REPLY_USER = 0x100, 0x200


def shown(queryset=None):
    queryset = ThreadEntry.objects.all() if queryset is None else queryset
    return queryset.alias(hidden=F("flags").bitand(HIDDEN)).filter(hidden=0)
