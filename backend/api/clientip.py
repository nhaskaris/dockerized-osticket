from django.conf import settings


def client_ip(request) -> str:
    """The address of the person, for throttling and logs.

    Behind the site's own reverse proxy (DJANGO_BEHIND_PROXY=1) the proxy appends the address it saw to
    X-Forwarded-For; with PROXY_HOPS proxies in a row, the entry PROXY_HOPS from the right is the client. Anything
    further left was written by the client itself and is never believed. Without a proxy only the socket counts.
    """
    peer = request.META.get("REMOTE_ADDR", "") or "unknown"
    if not settings.BEHIND_PROXY:
        return peer
    parts = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    if len(parts) >= settings.PROXY_HOPS:
        return parts[-settings.PROXY_HOPS][:64]
    return peer
