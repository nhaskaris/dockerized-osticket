import math
import re

from osticket_plugin import check


def problem(password, settings):
    if len(password) < int(settings.get("length") or 0):
        return f"Password is too short: it must be at least {int(settings['length'])} characters"
    if len(password) > int(settings.get("maxlength") or 128):
        return f"Password is too long: it must be at most {int(settings.get('maxlength') or 128)} characters"
    kinds = sum((any(c.islower() for c in password), any(c.isupper() for c in password),
                 any(c.isdigit() for c in password), any(not c.isalnum() for c in password)))
    if kinds < int(settings.get("classes") or 0):
        return "Password does not meet complexity requirements. Add upper and lower case letters, numbers and symbols"
    if wanted := int(settings.get("entropy") or 0):
        pool = sum(size for pattern, size in (("[a-z]", 26), ("[A-Z]", 26), ("[0-9]", 10), ("[!@#$%^&*()]", 10), (" ", 1),
                                               (r"[`~_=+\[{\]}\\|;:'\",<.>/?-]", 20), (r"[^\x00-\x7f]", 128))
                   if re.search(pattern, password))
        bits = len(password) * math.log2(pool or 1)
        if bits < wanted:
            return f"Password is not strong enough ({int(bits)} of {wanted} bits). Try a longer one"
    return None


@check("password.before_set")
def before_set(draft):
    if found := problem(draft.password, draft.settings):
        draft.refuse(found)


@check("sign_in.after")
def after_sign_in(signed):
    expires = int(signed.settings.get("expires") or 0)
    expired = expires and signed.password_age_days is not None and signed.password_age_days >= expires
    if expired or (signed.settings.get("onlogin") and problem(signed.password, signed.settings)):
        signed.require_new_password()
