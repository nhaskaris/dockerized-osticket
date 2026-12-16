from django.apps import AppConfig

from . import prefix  # noqa: F401  (connects the table prefix; must happen before the models are imported)


class OsticketConfig(AppConfig):
    """Models of the tables osTicket already has. They are read and written, never created or altered: the PHP site
    still owns the schema (every model is managed = False)."""

    name = "osticket"
    default_auto_field = "django.db.models.AutoField"
