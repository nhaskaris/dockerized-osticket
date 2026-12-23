"""Tells plugins about changes and sign-ins, from the requests that made them."""

import json
import logging
import re

from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from osticket.models import Event
from osticket_plugin import Activity
from osticket_plugin import Event as PluginEvent

from . import audit, plugins
from .clientip import client_ip
from .portal import SESSION as PORTAL

log = logging.getLogger("api.plugins")
TYPES = {"tickets": "T", "users": "U", "agents": "S", "departments": "D", "teams": "E", "roles": "R", "help-topics": "H",
         "organizations": "O", "tasks": "A", "slas": "V", "forms": "N", "lists": "L", "canned-responses": "B",
         "categories": "C", "emails": "M", "filters": "F", "faqs": "Q", "pages": "G"}
ACTIONS = ("created", "edited", "deleted", "viewed", "login", "logout")
VIEWS = re.compile(r"\A/api/v1/(portal/)?(tickets|users|tasks|organizations)/\d+\Z")


def _actor(request):
    session = getattr(request, "session", None)
    if session is None:
        return None
    if not request.path.startswith("/api/v1/portal/") and (staff := session.get("staff_id")):
        return "agent", staff
    if portal := session.get(PORTAL):
        return "user", portal.get("user")
    return None


def _write(activity: Activity, name: str = "") -> None:
    letter, number = ("S" if activity.actor_type == "agent" else "U"), activity.actor_id
    data = {"person": audit.names(letter, [number]).get(number, ""),
            "name": name or audit.names(activity.object_type, [activity.object_id]).get(activity.object_id, "")}
    event_id = Event.objects.filter(name=activity.action).values_list("pk", flat=True).first() or 0
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {audit.table()} (object_type, object_id, event_id, staff_id, user_id, data, ip, timestamp)"  # noqa: S608  # nosec B608
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [activity.object_type, activity.object_id, event_id,
                 activity.actor_id if activity.actor_type == "agent" else 0,
                 activity.actor_id if activity.actor_type == "user" else 0,
                 json.dumps(data, ensure_ascii=False), activity.ip, timezone.now().strftime("%Y-%m-%d %H:%M:%S")])
    except DatabaseError:
        log.warning("Not audited: this database has no usable ost_audit table", exc_info=True)


class ActivityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        view = request.method == "GET" and VIEWS.match(request.path)
        if not (view or (request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/v1/"))) \
                or not plugins.listening("on", "activity"):
            return self.get_response(request)
        before = _actor(request)
        gone = self._leaving(request)
        response = self.get_response(request)
        if response.status_code < 300:
            try:
                self._report(request, response, before, gone)
            except Exception:  # noqa: BLE001 - the change is made; a plugin must not turn it into an error
                log.exception("Activity not reported")
        return response

    @staticmethod
    def _leaving(request) -> dict[int, str]:
        """The names of what is about to be deleted, while it is still there."""
        parts = request.path.removeprefix("/api/v1/").strip("/").split("/")
        if len(parts) < 2 or parts[-2] not in TYPES:
            return {}
        ids = []
        if request.method == "DELETE" and parts[-1].isdigit():
            ids = [int(parts[-1])]
        elif parts[-1] == "bulk" and request.content_type == "application/json":
            try:
                asked = json.loads(request.body)
                if asked.get("action") == "delete":
                    ids = [i for i in asked.get("ids", []) if isinstance(i, int)]
            except (ValueError, AttributeError, TypeError):
                return {}
        return audit.names(TYPES[parts[-2]], ids) if ids else {}

    def _report(self, request, response, before, gone):
        parts = request.path.removeprefix("/api/v1/").strip("/").split("/")
        signing = "sessions" in parts
        actor = _actor(request) if signing and request.method != "DELETE" else before or _actor(request)
        if actor is None:
            return
        kind, actor_id = actor
        if signing:
            letter, number = "S" if kind == "agent" else "U", actor_id
            self._tell(request, kind, actor_id, "logout" if request.method == "DELETE" else "login", letter, number)
            return
        at = next((i for i, part in enumerate(parts) if part in TYPES), None)
        if at is None:
            return
        letter = TYPES[parts[at]]
        number = int(parts[at + 1]) if len(parts) > at + 1 and parts[at + 1].isdigit() else 0
        if parts[-1] == "bulk":
            asked = getattr(response, "renderer_context", None) or {}
            removed = getattr(asked.get("request"), "data", {}).get("action") == "delete"
            for done in (getattr(response, "data", None) or {}).get("done", []):
                if isinstance(done, int):
                    self._tell(request, kind, actor_id, "deleted" if removed else "edited", letter, done, gone.get(done, ""))
            return
        if request.method == "GET":
            action = "viewed"
        elif request.method == "DELETE" and len(parts) == at + 2:
            action = "deleted"
        elif request.method == "POST" and not number:
            action = "created"
            data = getattr(response, "data", None)
            values = data.get("values", data) if isinstance(data, dict) else {}
            number = values.get("id", 0)
        else:
            action = "edited"
        self._tell(request, kind, actor_id, action, letter, number, gone.get(number, ""))

    def _tell(self, request, kind, actor_id, action, letter, number, name=""):
        record = Activity(kind, actor_id, action, letter, number, client_ip(request), request.path,
                          lambda activity: _write(activity, name))
        for plugin_id, function, values in plugins._running("on", "activity"):
            plugins._call(plugin_id, function, PluginEvent("activity", None, values, activity=record,
                                                           log=logging.getLogger(f"plugin.{plugin_id}")))
