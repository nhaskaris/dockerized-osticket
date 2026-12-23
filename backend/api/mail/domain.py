"""Validator::is_email() with "Verify email addresses" on: the domain must be able to receive mail."""

import dns.exception
import dns.resolver

from osticket.models import Config


def accepts_mail(address: str) -> bool:
    """True also when DNS cannot be asked: an unreachable resolver must not lock people out."""
    domain = address.rsplit("@", 1)[-1]
    switched = Config.objects.filter(namespace="core", key="verify_email_addrs").values_list("value", flat=True).first()
    if switched in (None, "", "0") or domain.startswith("["):
        return True
    for record in ("MX", "A", "AAAA"):
        try:
            dns.resolver.resolve(domain + ".", record, lifetime=5)
            return True
        except dns.resolver.NoAnswer:
            continue
        except dns.resolver.NXDOMAIN:
            return False
        except (dns.exception.DNSException, OSError):
            return True
    return False
