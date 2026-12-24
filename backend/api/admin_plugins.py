"""Admin > Manage > Plugins: upload a .zip, confirm it with your password, add instances and switch them on."""

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess  # nosec B404 - runs this interpreter with a fixed command
import sys
import zipfile
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from osticket.models import Config
from osticket_plugin import describe, kit

from . import ldap_auth, plugins
from .admin_common import AdminView, validated
from .directory import invalid
from .i18n.current import say
from .passwords import verify
from .problems import Problem

MAX_ZIP = 5 * 1024 * 1024
MAX_UNPACKED, MAX_FILES = 20 * 1024 * 1024, 1000


def _allowed() -> None:
    if not settings.OST_PLUGINS_ENABLED:
        raise Problem(409, "plugins-disabled", "Plugins are switched off on this server (OST_PLUGINS_ENABLED=0)")


def _bad(message: str) -> Problem:
    return Problem(422, "invalid-plugin", message, errors={"file": [message]})


def unpack(data: bytes, target: Path) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise _bad("This is not a .zip file (old .phar plugins do not run here)") from None
    files = [i for i in archive.infolist() if not i.is_dir() and "__MACOSX" not in i.filename]
    if len(files) > MAX_FILES or sum(i.file_size for i in files) > MAX_UNPACKED:
        raise _bad("The plugin is too large")
    names = [i.filename for i in files]
    for info, name in zip(files, names, strict=True):
        parts = name.split("/")
        if name.startswith("/") or "\\" in name or ".." in parts or stat.S_ISLNK(info.external_attr >> 16):
            raise _bad(say('Unsafe path in the .zip: %s', name))
    # a zipped folder holds everything one level down
    skip = 1 if names and all("/" in n for n in names) and len({n.split("/")[0] for n in names}) == 1 else 0
    for info, name in zip(files, names, strict=True):
        path = target.joinpath(*name.split("/")[skip:])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(archive.read(info))


def inspect(folder: Path) -> dict:
    """Load the plugin in a process of its own, which gets none of this one's passwords."""
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(settings.BASE_DIR), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        done = subprocess.run([sys.executable, "-m", "osticket_plugin", "inspect", str(folder)],  # noqa: S603  # nosec B603
                              capture_output=True, text=True, timeout=20, env=env, cwd=folder)
        found = json.loads(done.stdout.strip().splitlines()[-1])
    except (subprocess.TimeoutExpired, ValueError, IndexError):
        raise _bad("The plugin could not be loaded") from None
    if "error" in found:
        raise _bad(found["error"])
    return found


def staged(token: str) -> Path:
    path = Path(settings.OST_PLUGINS_DIR) / ".staging" / token
    if not (token.isalnum() and len(token) == 24 and path.is_dir()):
        raise Problem(404, "not-found", "Upload the file again")
    return path


def settings_view(row: dict, stored: dict) -> dict:
    kinds = {i["key"]: i["type"] for i in row["manifest"].get("settings", [])}
    return {k: ({"set": bool(stored.get(k))} if kind == "secret" else stored.get(k)) for k, kind in kinds.items()}


def summary(plugin_id: str, row: dict) -> dict:
    manifest = row["manifest"]
    return {"id": plugin_id, "name": manifest["name"], "version": manifest["version"],
            "description": manifest.get("description", ""), "author": manifest.get("author", ""), "enabled": row["enabled"],
            "instances": len(row["instances"]), "enabled_instances": sum(i["enabled"] for i in row["instances"].values()),
            "error": row.get("error", ""), "previous_version": (row.get("previous") or {}).get("manifest", {}).get("version")}


def detail(plugin_id: str, row: dict) -> dict:
    return summary(plugin_id, row) | {
        "settings": row["manifest"].get("settings", []),
        "reacts_to": [describe(h) for h in row["handlers"]],
        "instance_list": [{"id": int(k), "name": v["name"], "enabled": v["enabled"], "settings": settings_view(row, v["settings"])}
                          for k, v in sorted(row["instances"].items(), key=lambda i: int(i[0]))]}


def find(plugin_id: str) -> dict:
    row = plugins.all_rows().get(plugin_id)
    if row is None:
        raise Problem(404, "not-found", "No such plugin")
    return row


class Plugins(AdminView):
    parser_classes = [MultiPartParser]

    def get(self, request):
        return Response({"enabled": settings.OST_PLUGINS_ENABLED,
                         "results": [summary(k, v) for k, v in plugins.all_rows().items()]})

    def post(self, request):
        """Check an uploaded .zip and keep it aside; nothing is installed until it is confirmed."""
        _allowed()
        upload = request.FILES.get("file")
        if upload is None:
            raise _bad("Send the .zip in the field \"file\"")
        if upload.size > MAX_ZIP:
            raise _bad("The .zip is larger than 5 MB")
        data = upload.read()
        token = hashlib.sha256(data).hexdigest()[:24]
        folder = Path(settings.OST_PLUGINS_DIR) / ".staging" / token
        shutil.rmtree(folder.parent, ignore_errors=True)
        folder.mkdir(parents=True)
        try:
            unpack(data, folder)
            found = inspect(folder)
        except Problem:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        manifest = found["manifest"]
        current = plugins.all_rows().get(manifest["id"])
        return Response({
            "token": token, "id": manifest["id"], "name": manifest["name"], "version": manifest["version"],
            "description": manifest.get("description", ""), "author": manifest.get("author", ""),
            "reacts_to": [describe(h) for h in found["handlers"]],
            "replaces_version": current["manifest"]["version"] if current else None})


def register(plugin_id: str, digest: str, found: dict) -> dict:
    """Write the unpacked code of this digest into the registry; a newer version keeps the one before it."""
    handlers = found["handlers"]
    with transaction.atomic():
        code = {"manifest": found["manifest"], "digest": digest, "handlers": handlers, "failures": 0, "error": ""}
        if plugin_id in plugins.all_rows():
            def change(row):
                if row["digest"] != code["digest"]:
                    dropped = (row.get("previous") or {}).get("digest")
                    row["previous"] = {k: row[k] for k in ("manifest", "digest", "handlers")}
                    if dropped and dropped != code["digest"]:
                        shutil.rmtree(plugins.directory(plugin_id, dropped), ignore_errors=True)
                row.update(code)

            return plugins.update(plugin_id, change)
        row = code | {"enabled": False, "instances": {}, "next": 1, "previous": None}
        Config.objects.create(namespace=plugins.NAMESPACE, key=plugin_id, value=json.dumps(row), updated=timezone.now())
        return row


class InstallInput(serializers.Serializer):
    token = serializers.CharField(max_length=24)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


class Install(AdminView):
    def post(self, request, plugin_id: str):
        _allowed()
        data = validated(InstallInput, request)
        staff = request.user.staff
        ok = ldap_auth.verify(staff.username, data["password"]) if ldap_auth.is_ldap(staff) \
            else verify(data["password"], staff.passwd).ok
        if not ok:
            raise invalid("password", "Invalid current password!")
        folder = staged(data["token"])
        found = inspect(folder)
        manifest = found["manifest"]
        if manifest["id"] != plugin_id:
            raise _bad("The upload holds another plugin")
        target = plugins.directory(plugin_id, data["token"])
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(folder, target)
        shutil.rmtree(folder, ignore_errors=True)
        row = register(plugin_id, data["token"], found)
        return Response(detail(plugin_id, row), status=201)


class Plugin(AdminView):
    def get(self, request, plugin_id: str):
        return Response(detail(plugin_id, find(plugin_id)))


class Rollback(AdminView):
    def post(self, request, plugin_id: str):
        def change(row):
            previous = row.get("previous")
            if not previous:
                raise Problem(409, "no-previous", "There is no earlier version")
            row["previous"] = {k: row[k] for k in ("manifest", "digest", "handlers")}
            row.update(previous, failures=0, error="")

        return Response(detail(plugin_id, plugins.update(plugin_id, change)))


class BulkInput(serializers.Serializer):
    ids = serializers.ListField(child=serializers.CharField(max_length=40), min_length=1, max_length=50)
    action = serializers.ChoiceField(choices=["enable", "disable", "delete"])


class Bulk(AdminView):
    def post(self, request):
        data = validated(BulkInput, request)
        done, failed = [], []
        for plugin_id in dict.fromkeys(data["ids"]):
            try:
                find(plugin_id)
                if data["action"] == "delete":
                    Config.objects.filter(namespace=plugins.NAMESPACE, key=plugin_id).delete()
                    shutil.rmtree(Path(settings.OST_PLUGINS_DIR) / plugin_id, ignore_errors=True)
                else:
                    on = data["action"] == "enable"
                    plugins.update(plugin_id, lambda row, on=on: row.update(enabled=on, failures=0, error=""))
                done.append(plugin_id)
            except Problem as exc:
                failed.append({"id": plugin_id, "detail": str(exc.detail)})
        return Response({"done": done, "failed": failed})


class InstanceInput(serializers.Serializer):
    name = serializers.CharField(max_length=100, required=False)
    enabled = serializers.BooleanField(required=False)
    settings = serializers.DictField(required=False)


def read_settings(plugin_id: str, row: dict, stored: dict, given: dict) -> dict:
    items = {i["key"]: i for i in row["manifest"].get("settings", [])}
    if unknown := set(given) - set(items):
        raise invalid(f"settings.{sorted(unknown)[0]}", "No such setting")
    out = {}
    for key, item in items.items():
        kind, name = item["type"], f"settings.{key}"
        if key not in given:
            out[key] = stored.get(key, item.get("default", False if kind == "bool" else ""))
        else:
            value = given[key]
            if kind == "bool":
                if not isinstance(value, bool):
                    raise invalid(name, "Must be true or false")
            elif isinstance(value, (bool, dict, list)) or len(str(value or "")) > 10_000:
                raise invalid(name, "Not a valid value")
            else:
                value = str(value if value is not None else "")
                if kind == "number" and value and not value.lstrip("-").isdigit():
                    raise invalid(name, "Enter a whole number")
                if kind == "choice" and value and value not in item["choices"]:
                    raise invalid(name, "Select a value from the list")
                if kind == "secret":
                    value = plugins.seal(plugin_id, value) if value else stored.get(key, "")  # blank keeps it
            out[key] = value
        if item.get("required") and kind != "bool" and out[key] in ("", None):
            raise invalid(name, say('%s is required', item['label']))
    return out


def save_instance(plugin_id: str, number: int | None, data: dict) -> dict:
    def change(row):
        nonlocal number
        current = row["instances"].get(str(number)) if number else None
        if number and current is None:
            raise Problem(404, "not-found", "No such instance")
        current = current or {"name": "", "enabled": False, "settings": {}}
        current["name"] = data.get("name", current["name"]).strip()
        if not current["name"]:
            raise invalid("name", "Name is required")
        current["enabled"] = data.get("enabled", current["enabled"])
        current["settings"] = read_settings(plugin_id, row, current["settings"], data.get("settings", {}))
        if not number:
            number, row["next"] = row["next"], row["next"] + 1
        row["instances"][str(number)] = current

    return detail(plugin_id, plugins.update(plugin_id, change))


class Instances(AdminView):
    def post(self, request, plugin_id: str):
        return Response(save_instance(plugin_id, None, validated(InstanceInput, request)), status=201)


class Instance(AdminView):
    def get(self, request, plugin_id: str, number: int):
        found = next((i for i in detail(plugin_id, find(plugin_id))["instance_list"] if i["id"] == number), None)
        if found is None:
            raise Problem(404, "not-found", "No such instance")
        return Response(found)

    def patch(self, request, plugin_id: str, number: int):
        return Response(save_instance(plugin_id, number, validated(InstanceInput, request)))

    def delete(self, request, plugin_id: str, number: int):
        def change(row):
            if row["instances"].pop(str(number), None) is None:
                raise Problem(404, "not-found", "No such instance")

        return Response(detail(plugin_id, plugins.update(plugin_id, change)))


class StarterKit(AdminView):
    """GET ?template=&id=&name=: the files to write a plugin with, as a .zip."""

    def get(self, request):
        template = request.query_params.get("template", "ticket-action")
        plugin_id = request.query_params.get("id", "my-plugin")
        name = request.query_params.get("name", "My plugin")[:100]
        try:
            data = kit.build(template, plugin_id, name)
        except ValueError as exc:
            raise Problem(422, "invalid", str(exc)) from None
        response = HttpResponse(data, content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="{plugin_id}-starter.zip"'
        return response


class Templates(AdminView):
    def get(self, request):
        return Response({"results": [{"id": k, "name": v["name"], "description": v["description"]} for k, v in kit.TEMPLATES.items()],
                         "prompt": kit.PROMPT})
