import json
import urllib.parse
import urllib.request

from osticket_plugin import challenge, check

VERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def ask(secret, token, ip):
    """True = passed, False = refused, None = could not ask."""
    body = urllib.parse.urlencode({"secret": secret, "response": token, "remoteip": ip}).encode()
    try:
        with urllib.request.urlopen(VERIFY, body, timeout=8) as response:  # nosec B310
            return bool(json.load(response).get("success"))
    except (OSError, ValueError):
        return None


def asked(settings, kind):
    return bool(settings.get("site_key") and settings.get("secret_key") and settings.get("scope_" + kind))


@check("sign_in.before")
def verify(draft):
    if not asked(draft.settings, draft.kind):
        return
    if not draft.token or len(draft.token) > 4096:
        draft.refuse("Please complete the security check")
    passed = ask(draft.settings["secret_key"].strip(), draft.token, draft.ip)
    if passed is None:
        draft.refuse("The security check could not be verified. Please try again.")
    if not passed:
        draft.refuse("The security check failed. Please try again.")


@challenge
def widget(settings):
    scopes = [kind for kind in ("agent", "user", "guest_ticket", "register", "reset", "status") if asked(settings, kind)]
    if scopes:
        return {"type": "turnstile", "site_key": settings["site_key"].strip(), "scopes": scopes,
                "script": "https://challenges.cloudflare.com/turnstile/v0/api.js", "theme": settings.get("theme") or "auto"}
