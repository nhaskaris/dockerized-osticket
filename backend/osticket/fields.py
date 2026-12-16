from django.db import models


class LegacyForeignKey(models.ForeignKey):
    """osTicket's "no related row" is 0 in a NOT NULL column, and the tables have no database foreign keys.

    - reading 0 gives None, so `ticket.staff` is None for an unassigned ticket instead of a failed lookup;
    - writing None stores 0 again, so the PHP side keeps seeing what it expects;
    - no database constraint is declared or created.
    Filter an unassigned ticket with `staff_id=0`; `staff__isnull=True` would look for NULL, which never occurs.
    """

    zero_means_none = True

    def __init__(self, to, **kwargs):
        kwargs.setdefault("on_delete", models.DO_NOTHING)
        kwargs.setdefault("db_constraint", False)
        kwargs.setdefault("null", True)
        kwargs.setdefault("blank", True)
        kwargs.setdefault("related_name", "+")
        super().__init__(to, **kwargs)

    def get_db_prep_save(self, value, connection):
        if value is None:
            return 0
        return super().get_db_prep_save(value, connection)

    def from_db_value(self, value, expression, connection):
        return None if value == 0 else value


def reference(to, **kwargs):
    """A real relation whose column can really be NULL (no 0 convention), without a database constraint."""
    kwargs.setdefault("on_delete", models.DO_NOTHING)
    kwargs.setdefault("db_constraint", False)
    kwargs.setdefault("related_name", "+")
    return models.ForeignKey(to, **kwargs)
