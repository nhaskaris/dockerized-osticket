"""The addresses of the PHP pages, so that bookmarks and links in mails already sent keep working: the portal's pages,
the agents' old pages (sent on to scp/app/), the logos and the generated avatars."""

import html
import io
import json
import re
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponse, HttpResponseNotFound, HttpResponseRedirect
from django.urls import re_path
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_safe
from PIL import Image
from rest_framework.request import Request

from osticket.models import File, IssueSubscriber, Service, Staff, Ticket

from . import files, richtext
from .i18n import resolve
from .portal import core, online, sign_in, sign_out, switched_on, visitor
from .portal_account import _ticket_token
from .portal_public import Logo
from .portal_status import TOKEN
from .problems import Problem
from .security import ip_allowed

SHEETS = {"login.php": "auth", "account.php": "auth", "profile.php": "auth", "pwreset.php": "auth",
          "status.php": "status", "view.php": "access"}
CSP = ("img-src 'self' data: https://www.gravatar.com http://www.gravatar.com; "
       "script-src 'self' https://www.google.com https://www.gstatic.com https://www.recaptcha.net "
       "https://challenges.cloudflare.com 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src 'self' data: https://fonts.gstatic.com; "
       "frame-src https://www.google.com https://www.recaptcha.net https://challenges.cloudflare.com; object-src 'none'")
SPRITE, GRID, MAX_AVATAR = "avatar-sprite-ateam.png", 96, 512


def url(path: str) -> str:
    return settings.OST_ROOT_PATH + path


def go(path: str) -> HttpResponseRedirect:
    return HttpResponseRedirect(url(path))


def number(request, name: str) -> int:
    value = request.GET.get(name, "")
    return int(value) if re.fullmatch(r"[0-9]{1,10}", value) else 0


def _script_json(data: dict) -> str:
    text = json.dumps(data, ensure_ascii=False)
    for char in "<>&'\u2028\u2029":
        text = text.replace(char, f"\\u{ord(char):04x}")
    return text


def shell(request, script: str, **extra) -> HttpResponse:
    """client_app_shell(): the same React page for every address; the portal reads the address to pick the screen."""
    try:
        page = Path(settings.OST_APP_DIR, "client.html").read_text(encoding="utf-8")
    except OSError:
        return HttpResponse("The portal is not built (frontend/: npm run build)", status=500, content_type="text/plain")
    sheets = ["base", "layout", "forms"] + ([SHEETS[script]] if script in SHEETS else [])
    head = "".join(
        f'<link rel="stylesheet" href="{url(f"css/modern/{name}.css")}"'
        f'{f' data-sheet="{name}"' if name in SHEETS.values() else ""}>\n' for name in sheets)
    head += "".join(f'<link rel="stylesheet" href="{url(f"css/{name}.css")}">\n' for name in ("flags", "font-awesome.min"))
    head += "".join(f'<link rel="icon" type="image/png" href="{url(f"images/oscar-favicon-{size}.png")}" sizes="{size}">\n'
                    for size in ("32x32", "16x16"))
    head += f"<script>window.OST={_script_json({'root': settings.OST_ROOT_PATH, 'page': script, **extra})};</script>\n"
    title = html.escape(html.unescape(core("helpdesk_title") or "osTicket :: Support Ticket System"))
    page = re.sub(r"<title>.*?</title>", lambda _: f"<title>{title}</title>", page, count=1, flags=re.I | re.S)
    page = re.sub(r"</head>", lambda _: head + "</head>", page, count=1, flags=re.I)
    response = HttpResponse(page, content_type="text/html; charset=UTF-8")
    ancestors = " ".join(html.unescape(core("allow_iframes")).replace(",", " ").split()).replace(";", "") or "'self'"
    videos = "".join(f" https://{d} https://www.{d}" for d in richtext.video_domains())
    policy = CSP.replace("frame-src", "frame-src" + videos)
    if core("allow_external_images") not in ("", "0"):
        policy = policy.replace("img-src", "img-src https: http:")
    response["Content-Security-Policy"] = f"frame-ancestors {ancestors}; {policy}"
    response["Content-Language"] = resolve.for_request(request).replace("_", "-")
    response["Cache-Control"] = "no-cache"
    return response


def portal_view(view):
    """The framing rule is the Content-Security-Policy of the page, and the IP access list covers these pages too."""
    @xframe_options_exempt
    @require_safe
    def wrapped(request, *args, **kwargs):
        if not ip_allowed(request, portal=True):
            return HttpResponse("Access denied", status=403, content_type="text/plain")
        return view(Request(request), *args, **kwargs)
    return wrapped


@portal_view
def home(request, **_):
    return shell(request, "index.php")


@portal_view
def page(request, script: str, **_):
    return shell(request, script)


@portal_view
def site_page(request, slug: str):
    return shell(request, "index.php", slug=re.sub(r"[^\w]+", "-", slug.strip("/").lower()).strip("-"))


@portal_view
def view_ticket(request):
    """view.php: the ticket link of the mails. A valid token signs its owner in, as the PHP page did."""
    token, who = request.GET.get("auth", ""), visitor(request) if online() else None
    if token and online():
        try:
            user, ticket = _ticket_token(token)
        except Problem:
            pass  # an old or wrong link: the form that asks for the address and number
        else:
            if who is None or who.user.pk != user.pk:
                sign_in(request, user, None, ticket.pk)
            return go(f"tickets.php?id={ticket.pk}")
    if who and (ticket_id := number(request, "id")):
        return go(f"tickets.php?id={ticket_id}")
    return shell(request, "view.php")


@portal_view
def open_ticket(request):
    if switched_on("clients_only"):
        who = visitor(request)
        if core("client_registration", "public") == "disabled":
            return go("view.php")
        if who is None or who.guest:
            return go("login.php")
    return shell(request, "open.php")


@portal_view
def signed_in_page(request, script: str):
    if online() and visitor(request) is None:
        return go("login.php")
    return shell(request, script)


@portal_view
def account(request):
    if core("client_registration", "public") == "disabled":
        return go("index.php")
    return shell(request, "account.php")


@portal_view
def email_change(request):
    response = shell(request, "email-change.php")
    response["Referrer-Policy"], response["Cache-Control"] = "no-referrer", "no-store"
    return response


@portal_view
def system_status(request):
    """status.php: the page, the confirm and unsubscribe links of the mails, and the monitoring heartbeat."""
    action, token = request.GET.get("a", ""), request.GET.get("t", "")
    valid = bool(TOKEN.match(token))
    if action == "beat":
        service = Service.objects.filter(check_type="heartbeat", check_token=token) if valid else Service.objects.none()
        ok = bool(service.update(last_beat=timezone.now()))
        return HttpResponse("ok\n" if ok else "unknown token\n", status=200 if ok else 404, content_type="text/plain")
    if action == "unsub":
        ok = valid and IssueSubscriber.objects.filter(token=token).delete()[0] > 0
        request.session["status_flash"] = (
            {"type": "notice", "text": "You have been unsubscribed."} if ok else
            {"type": "error", "text": "This link is no longer valid. You may already be unsubscribed."})
        return go("status.php")
    if not switched_on("status_public"):
        return HttpResponseNotFound("Page not found", content_type="text/plain")
    if action == "confirm":
        found = IssueSubscriber.objects.filter(token=token) if valid else IssueSubscriber.objects.none()
        ok = found.exists()
        found.update(confirmed=1)
        request.session["status_flash"] = (
            {"type": "notice", "text": "Your subscription is confirmed. You will get an email when this status changes."}
            if ok else {"type": "error", "text": "This confirmation link is not valid."})
        return go("status.php")
    return go("status.php?range=all") if action == "history" else shell(request, "status.php")


@portal_view
def offline(request):
    return shell(request, "offline.php") if not online() else go("index.php")


@portal_view
def logout(request):
    if request.META.get("HTTP_SEC_FETCH_SITE") != "cross-site":
        sign_out(request)
    return go("index.php")


@require_safe
def client_logo(request):
    return Logo().get(Request(request))


def _stored_image(*keys: str) -> HttpResponse | None:
    for key in keys:
        value = core(key)
        if value.isdigit() and (file := File.objects.filter(pk=int(value), type__in=files.INLINE_IMAGES,
                                                            ft__in=("L", "B")).first()):
            response = HttpResponse(files.content(file), content_type=file.type)
            response["X-Content-Type-Options"] = "nosniff"
            response["Cache-Control"] = "private, max-age=86400"
            return response
    return None


@require_safe
def staff_logo(request):
    if "backdrop" in request.GET:
        return _stored_image("staff_backdrop_id") or go("scp/images/login-headquarters.jpg")
    keys = ("staff_dark_logo_id", "staff_logo_id") if "dark" in request.GET else ("staff_logo_id",)
    return _stored_image(*keys) or go("scp/images/ost-logo.png")


@require_safe
def avatar(request):
    """RandomAvatar: one tile of each row of the sprite, the column picked by a digit of the id."""
    uid, mode = request.GET.get("uid"), request.GET.get("mode")
    if uid is None or mode is None:
        return HttpResponse("`uid` and `mode` parameters are required", status=400, content_type="text/plain")
    size = request.GET.get("size")
    if size is not None and not (re.fullmatch(r"[1-9][0-9]{0,2}", size) and int(size) <= MAX_AVATAR):
        return HttpResponse("Invalid avatar size", status=422, content_type="text/plain")
    sprite = Path(settings.OST_ASSETS_DIR or settings.OST_IMAGES_DIR, SPRITE)
    if mode != "ateam" or not sprite.is_file():
        return go("images/mystery-oscar.png")
    with Image.open(sprite) as image:
        source = image.convert("RGBA")
    picture = Image.new("RGBA", (GRID, GRID), "white")
    columns = source.width // GRID
    for row in range(source.height // GRID):
        digit = uid[row] if row < len(uid) else "0"
        column = (int(digit, 16) if digit in "0123456789abcdefABCDEF" else 0) % columns
        picture.alpha_composite(source, (0, 0), (column * GRID, row * GRID, (column + 1) * GRID, (row + 1) * GRID))
    if size:
        picture = picture.resize((int(size), int(size)), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    picture.convert("RGB").save(out, "PNG")
    response = HttpResponse(out.getvalue(), content_type="image/png")
    response["Cache-Control"] = "public, max-age=86400"
    return response


APP = "scp/app/"


# the classic agent pages and the screen that replaced each (as the PHP files forwarded them)
SCREENS = {
    "apikeys": "admin/manage/apikey", "audits": "admin/audits", "banlist": "admin/manage/ban", "canned": "kb/canned",
    "categories": "kb/categories", "dashboard": "dashboard", "departments": "admin/departments", "directory": "directory",
    "emails": "admin/manage/email", "emailsettings": "admin/manage/setemails", "filters": "admin/manage/filter",
    "forms": "admin/manage/form", "helptopics": "admin/manage/topic", "issues": "issues", "lists": "admin/manage/list",
    "logs": "admin/logs", "pages": "admin/manage/page", "plugins": "admin/manage/plugin", "queues": "admin/manage/settickets",
    "roles": "admin/roles", "schedules": "admin/manage/schedule", "slas": "admin/manage/sla", "staff": "admin/agents",
    "system": "admin/system", "teams": "admin/teams", "templates": "admin/manage/tplset",
}
SETTINGS = {"pages": "setpages", "system": "setsystem", "tickets": "settickets", "tasks": "settasks", "agents": "setagents",
            "users": "setusers", "kb": "setkb", "webhooks": "webhook"}


@require_safe
def staff_app(request, **_):
    return go(APP)


@require_safe
def staff_screen(request, page: str):
    if page in ("admin", "settings"):
        return go(f"{APP}#/admin/manage/{SETTINGS.get(request.GET.get('t', ''), 'setsystem')}")
    record = number(request, "id") if page in ("canned", "categories") else 0
    return go(f"{APP}#/{SCREENS[page]}" + (f"/{record}" if record else ""))


@require_safe
def staff_login(request):
    result = request.GET.get("sso", "")  # where the single sign-on comes back to
    return go(f"{APP}?sso={quote(result, safe='')}#/login" if result else f"{APP}#/login")


@require_safe
def staff_reset(request):
    token = request.GET.get("token", "")
    return go(f"{APP}#/reset/{quote(token, safe='')}" if token else f"{APP}#/reset")


@require_safe
def staff_ticket(request):
    if ticket_id := number(request, "id"):
        return go(f"{APP}#/ticket/{ticket_id}")
    wanted = request.GET.get("number", "")
    signed_in = request.session.get("staff_id") and Staff.objects.filter(pk=request.session["staff_id"]).exists()
    if wanted and signed_in and (ticket := Ticket.objects.filter(number=wanted).first()):
        return go(f"{APP}#/ticket/{ticket.pk}")
    return go(APP)


@require_safe
def staff_task(request):
    if task_id := number(request, "id"):
        return go(f"{APP}#/tasks/task/{task_id}")
    queue = request.GET.get("status", "")
    return go(f"{APP}#/tasks" + (f"/{queue}" if queue in ("assigned", "overdue", "closed") else ""))


def staff_record(request, screen: str, part: str):
    found = number(request, "id")
    return go(f"{APP}#/{screen}" + (f"/{part}/{found}" if found else ""))


@require_safe
def staff_kb(request):
    category, article = number(request, "cid"), number(request, "id")
    if article:
        edit = "/edit" if request.GET.get("a") == "edit" else ""
        return go(f"{APP}#/kb/faq/{article}{edit}")
    if request.GET.get("a") == "add":
        return go(f"{APP}#/kb/faq/new" + (f"/{category}" if category else ""))
    return go(f"{APP}#/kb" + (f"/cat/{category}" if category else ""))


urlpatterns = [
    re_path(r"^(?:index\.php)?$", home),
    re_path(r"^kb/(?:index\.php)?$", home),
    re_path(r"^kb/faq\.php$", page, {"script": "faq.php"}),
    re_path(r"^pages/(?:index\.php/)?(?P<slug>[^.]*)$", site_page),
    re_path(r"^view\.php$", view_ticket),
    re_path(r"^open\.php$", open_ticket),
    re_path(r"^login\.php$", page, {"script": "login.php"}),
    re_path(r"^pwreset\.php$", page, {"script": "pwreset.php"}),
    re_path(r"^tickets\.php$", signed_in_page, {"script": "tickets.php"}),
    re_path(r"^profile\.php$", signed_in_page, {"script": "profile.php"}),
    re_path(r"^account\.php$", account),
    re_path(r"^email-change\.php$", email_change),
    re_path(r"^status\.php$", system_status),
    re_path(r"^offline\.php$", offline),
    re_path(r"^logout\.php$", logout),
    re_path(r"^logo\.php$", client_logo),
    re_path(r"^avatar\.php$", avatar),
    re_path(r"^scp/logo\.php$", staff_logo),
    re_path(r"^scp/login\.php$", staff_login),
    re_path(r"^scp/pwreset\.php$", staff_reset),
    re_path(r"^scp/tickets\.php$", staff_ticket),
    re_path(r"^scp/tasks\.php$", staff_task),
    re_path(r"^scp/users\.php$", require_safe(staff_record), {"screen": "users", "part": "user"}),
    re_path(r"^scp/orgs\.php$", require_safe(staff_record), {"screen": "orgs", "part": "org"}),
    re_path(r"^scp/(?:kb|faq)\.php$", staff_kb),
    re_path(r"^scp/profile\.php$", lambda request: go(f"{APP}#/profile")),
    re_path(r"^scp/(?:index\.php)?$", staff_app),
    re_path(rf"^scp/(?P<page>admin|settings|{'|'.join(SCREENS)})\.php$", staff_screen),
]
