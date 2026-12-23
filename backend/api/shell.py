"""What the agent panel draws around every screen: menu, logo, name and what this agent may do."""

from rest_framework.response import Response
from rest_framework.views import APIView

from osticket.models import Config

from . import actions, audit, canned, kb, languages, twofa
from .directory import has_perm
from .permissions import CREATE
from .profile import configured_languages

# (id, label, the page it replaced, tooltip, permission needed)
TABS = (("dashboard", "Dashboard", "dashboard.php", "Agent Dashboard", None),
        ("users", "Users", "users.php", "User Directory", "user.dir"),
        ("tasks", "Tasks", "tasks.php", "Task Queue", None),
        ("tickets", "Tickets", "tickets.php", "Ticket Queue", None),
        ("kbase", "Knowledgebase", "kb.php", "Knowledgebase", None),
        ("issues", "Issues", "issues.php", "Issues & System Status", None))


def logo_url(key: str, query: str = "") -> str:
    changed = Config.objects.filter(namespace="core", key=key).values_list("updated", flat=True).first()
    return f"/scp/logo.php?{query}{int(changed.timestamp()) if changed else 0}"


class Shell(APIView):
    enrolment_ok = True
    password_ok = True

    def get(self, request):
        staff = request.user.staff
        roles = canned._roles(staff).values()
        offered = sorted(configured_languages())
        dark = actions.core_config("staff_dark_logo_id", "0")
        return Response({
            "nav": [{"id": key, "name": name, "title": title, "href": href} for key, name, href, title, needs in TABS
                    if not needs or has_perm(staff, needs)],
            "logo": logo_url("staff_logo_id"),
            "logo_dark": logo_url("staff_dark_logo_id", "dark&") if dark not in (None, "", "0") else "",
            "name": f"{staff.firstname or ''} {staff.lastname or ''}".strip() or staff.username,
            "first_name": staff.firstname or "",
            "admin": bool(staff.isadmin),
            "audit": bool(staff.isadmin) and audit.available(),
            "force": bool(request._request.session.get("force_pw")) or twofa.needs_setup(staff),
            "languages": [{"code": c, "name": languages.describe(c)} for c in offered] if len(offered) > 1 else [],
            "language": staff.lang or actions.core_config("system_language", "en_US") or "en_US",
            "can_create": any(CREATE in perms for perms in roles),
            "kb_manage": kb.can_manage(staff),
            "kb_canned": actions.core_flag("enable_canned_responses", True) and any(canned.MANAGE in p for p in roles),
        })
