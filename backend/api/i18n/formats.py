"""Dates and numbers written the way the reader writes them: the agent's own "Preferred Locale", else the help desk's
default locale, else the language of the request."""

from babel import Locale, UnknownLocaleError
from babel.dates import format_date, format_datetime
from babel.numbers import format_decimal

from osticket.models import Config

from .resolve import for_request, is_portal


def locale_of(request) -> Locale:
    codes = []
    if request is not None:
        if not is_portal(request):
            codes.append(getattr(getattr(getattr(request, "user", None), "staff", None), "locale", ""))
        codes.append(Config.objects.filter(namespace="core", key="default_locale").values_list("value", flat=True).first())
        codes.append(for_request(request))
    for code in codes:
        if code:
            try:
                return Locale.parse(code.replace("-", "_"))
            except (ValueError, UnknownLocaleError):
                continue
    return Locale("en", "US")


def tag(request) -> str:
    """The same as the browser names it ("el", "en-US")."""
    return str(locale_of(request)).replace("_", "-")


def date(request, value, length: str = "long") -> str:
    return format_date(value, length, locale=locale_of(request))


def date_time(request, value) -> str:
    return format_datetime(value, "short", tzinfo=value.tzinfo, locale=locale_of(request))


def decimal(request, value: float) -> str:
    return format_decimal(value, format="#,##0.0", locale=locale_of(request))
