"""The one place that picks a language. Only the enabled ones count: the help desk's own and its secondary languages."""

from osticket.models import Config, UserAccount


def enabled() -> list[str]:
    """The default language first, then the secondary ones."""
    values = dict(Config.objects.filter(namespace="core", key__in=("system_language", "secondary_langs"))
                  .values_list("key", "value"))
    codes = [values.get("system_language") or "en_US", *(values.get("secondary_langs") or "").split(",")]
    found: dict[str, str] = {}
    for code in (c.strip() for c in codes):
        if code:
            found.setdefault(_plain(code), code)  # a secondary list may repeat the default, which stays first
    return list(found.values())


def _plain(code: str) -> str:
    return code.strip().replace("-", "_").lower()


def match(code: str, codes: list[str]) -> str | None:
    """The enabled code for a wanted one: the same locale, else one of the same language."""
    wanted = _plain(code or "")
    if not wanted:
        return None
    base = wanted.split("_")[0]
    return (next((c for c in codes if _plain(c) == wanted), None)
            or next((c for c in codes if _plain(c).split("_")[0] == base), None))


def _accepted(header: str) -> list[str]:
    """The browser's languages, most wanted first."""
    weighted = []
    for part in header.split(","):
        tag, _, params = part.partition(";")
        try:
            weight = float(params.partition("=")[2]) if params else 1.0
        except ValueError:
            weight = 0.0
        if tag.strip() and tag.strip() != "*" and weight > 0:
            weighted.append((weight, tag.strip()))
    return [tag for _, tag in sorted(weighted, key=lambda pair: -pair[0])]


def choose(*wanted: str) -> str:
    codes = enabled()
    return next((found for code in wanted if (found := match(code, codes))), codes[0])


def is_portal(request) -> bool:
    path = request.path_info
    return path.startswith("/api/v1/portal") or not path.startswith("/api/")


def _preferred(request) -> str:
    """What the signed-in person saved: an agent's profile, or a customer's account."""
    if is_portal(request):
        from ..portal import SESSION  # late: the portal asks this module for its language

        data = getattr(request, "session", {}).get(SESSION) or {}
        if not data.get("user"):
            return ""
        return UserAccount.objects.filter(user_id=data["user"]).values_list("lang", flat=True).first() or ""
    return getattr(getattr(getattr(request, "user", None), "staff", None), "lang", "") or ""


def for_request(request) -> str:
    """?lang=, else the saved preference, else the browser's, else the default."""
    return choose(request.GET.get("lang", ""), _preferred(request), *_accepted(request.META.get("HTTP_ACCEPT_LANGUAGE", "")))
