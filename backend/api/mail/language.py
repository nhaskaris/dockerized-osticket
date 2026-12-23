"""What an e-mail is written in: the recipient's own language when they saved one and it is enabled, else the
department's template set as it is."""

from osticket.models import UserAccount

from ..i18n import catalog, resolve


def _enabled(code: str | None) -> str:
    return resolve.match(code or "", resolve.enabled()) or ""


def of_staff(staff) -> str:
    return _enabled(getattr(staff, "lang", ""))


def of_user(user_id: int | None) -> str:
    """Guests have no account, and so no saved language."""
    if not user_id:
        return ""
    return _enabled(UserAccount.objects.filter(user_id=user_id).values_list("lang", flat=True).first())


def word(lang: str, text: str) -> str:
    """A fixed word of an e-mail (marked N_ where it is written)."""
    if not lang or lang.lower().startswith("en") or (found := catalog.find(lang)) is None:
        return text
    return catalog.words(found).get(text, text)
