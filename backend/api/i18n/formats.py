"""Dates and numbers written the way the reader writes them: the agent's own "Preferred Locale", else the help desk's
default locale, else the language of the request. Admin Panel > Settings > Date and Time Format can fix the patterns
(ICU, as PHP used) or force the 24-hour clock."""

from babel import Locale, UnknownLocaleError
from babel.dates import format_date, format_datetime
from babel.numbers import format_decimal

from osticket.models import Config

from . import current
from .resolve import for_request, is_portal

PATTERNS = {"date": "date_format", "time": "time_format", "datetime": "datetime_format"}


def chosen() -> dict:
    """{"mode": "" (the locale's own), "24" or "custom"}, the latter with the patterns."""
    held = current.state()
    if held is not None and "dates" in held:
        return held["dates"]
    values = dict(Config.objects.filter(namespace="core", key__in=("date_formats", *PATTERNS.values()))
                  .values_list("key", "value"))
    out = {"mode": values.get("date_formats") or ""}
    if out["mode"] == "custom":
        out |= {kind: values.get(key) or "" for kind, key in PATTERNS.items()}
    if held is not None:
        held["dates"] = out
    return out


def custom(value, kind: str, locale: Locale) -> str:
    """The value in the pattern the administrator typed; "" when there is none or it cannot be read."""
    pattern = chosen().get(kind)
    if not pattern:
        return ""
    try:
        return format_datetime(value, pattern, tzinfo=value.tzinfo, locale=locale)
    except Exception:  # noqa: BLE001 - a mistyped pattern must not break a page or an e-mail
        return ""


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
    pattern, locale = chosen().get("date"), locale_of(request)
    try:
        return format_date(value, pattern or length, locale=locale)
    except Exception:  # noqa: BLE001 - a mistyped pattern
        return format_date(value, length, locale=locale)


def date_time(request, value) -> str:
    locale = locale_of(request)
    if text := custom(value, "datetime", locale):
        return text
    if chosen()["mode"] == "24":
        clock = locale.time_formats["short"].pattern.replace("a", "").replace("h", "H").strip()
        return f"{format_date(value, 'short', locale=locale)} {format_datetime(value, clock, tzinfo=value.tzinfo, locale=locale)}"
    return format_datetime(value, "short", tzinfo=value.tzinfo, locale=locale)


def decimal(request, value: float) -> str:
    return format_decimal(value, format="#,##0.0", locale=locale_of(request))
