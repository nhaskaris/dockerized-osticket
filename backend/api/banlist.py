"""The system ban list (Banlist class): an e-mail address is banned by an "email equals" rule of the filter named
SYSTEM BAN LIST, which rejects new tickets and messages from that address."""

from django.utils import timezone

from osticket.models import Filter, FilterAction, FilterRule

NAME = "SYSTEM BAN LIST"


def system_list() -> Filter:
    found = Filter.objects.filter(name=NAME).first()
    if found:
        return found
    now = timezone.now()
    found = Filter.objects.create(
        execorder=99, isactive=1, flags=0, status=0, match_all_rules=0, stop_onmatch=0, target="Email", email=None,
        name=NAME, notes="Internal list for email banning. Do not remove", created=now, updated=now)
    FilterAction.objects.create(filter=found, sort=1, type="reject", configuration="[]", updated=now)
    return found


def _rules(address: str):
    return FilterRule.objects.filter(filter=system_list(), what="email", how="equal", val=address)


def includes(address: str) -> bool:
    return bool(address) and _rules(address).exists()


def is_banned(address: str) -> bool:
    """Banlist::isBanned(): the list and the rule must both be active."""
    flt = Filter.objects.filter(name=NAME, isactive=1).first()
    return bool(flt and address and FilterRule.objects.filter(filter=flt, what="email", val=address, isactive=1).exists())


def add(address: str) -> None:
    now = timezone.now()
    FilterRule.objects.create(filter=system_list(), what="email", how="equal", val=address, isactive=1, notes="",
                              created=now, updated=now)


def remove(address: str) -> bool:
    count, _ = _rules(address).delete()
    return bool(count)
