import hmac

from osticket_plugin import identify


@identify
def from_proxy(request):
    """Anyone can send a header, so the name counts only next to the secret that the proxy alone knows."""
    secret = str(request.settings.get("secret") or "")
    given = request.headers.get(str(request.settings.get("secret_header") or "").lower(), "")
    if len(secret) < 16 or not hmac.compare_digest(given.encode(), secret.encode()):
        return None
    return request.headers.get(str(request.settings.get("user_header") or "").lower(), "").strip() or None
