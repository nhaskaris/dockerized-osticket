"""The dashboard's system logs and information page (app-system.php, class.updatecheck.php)."""

import json
import logging
import platform
import re
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from datetime import time as daytime
from pathlib import Path
from zoneinfo import ZoneInfo

import django
from django.conf import settings
from django.db import connection
from django.utils import timezone

from osticket.models import Config, Syslog

from . import actions, languages
from .exports import stamp
from .problems import Problem
from .translations import phar_member

log = logging.getLogger("api.system")
LOG_TYPES = ("Error", "Warning", "Debug")
LOG_ORDER = {"title": "title", "type": "log_type", "date": "created", "ip": "ip_address"}
FEED = "https://api.github.com/repos/nhaskaris/dockerized-osticket/releases/latest"


def _zone(staff):
    try:
        return ZoneInfo(staff.timezone) if staff.timezone else UTC
    except (KeyError, ValueError):
        return UTC


def logs(staff, kind: str, first, last, ordering: str):
    """`first` and `last` are whole days in the agent's time zone."""
    key = ordering.lstrip("-")
    if key not in LOG_ORDER:
        raise Problem(422, "invalid", f"ordering must be one of {', '.join(LOG_ORDER)}")
    if kind and kind not in LOG_TYPES:
        raise Problem(422, "invalid", f"type must be one of {', '.join(LOG_TYPES)}")
    if first and last and first > last:
        raise Problem(422, "invalid", "Entered date span is invalid")
    rows = Syslog.objects.all()
    if kind:
        rows = rows.filter(log_type=kind)
    if first:
        rows = rows.filter(created__gte=datetime.combine(first, daytime.min, _zone(staff)))
    if last:
        rows = rows.filter(created__lt=datetime.combine(last + timedelta(days=1), daytime.min, _zone(staff)))
    column = ("-" if ordering.startswith("-") else "") + LOG_ORDER[key]
    return rows.order_by(column, "-log_id")


def log_row(staff, row: Syslog) -> dict:
    return {"id": row.pk, "title": row.title, "type": row.log_type, "date": stamp(row.created, staff), "ip": row.ip_address}


# ---- releases ------------------------------------------------------------------------------------------------

def version() -> str:
    try:
        return Path(settings.OST_VERSION_FILE).read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def _setting(key: str, default: str = "") -> str:
    return actions.core_config(key, default) or default


def _cached() -> dict:
    try:
        data = json.loads(_setting("update_latest"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _numbers(tag: str) -> tuple[int, ...]:
    found = [int(n) for n in re.findall(r"\d+", tag)[:4]]
    return tuple(found + [0] * (4 - len(found)))


def _fetch(url: str) -> tuple[dict | None, str]:
    if not url.startswith(("https://", "http://")):
        return None, "Unexpected answer"
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",  # noqa: S310
                                                   "User-Agent": "osticket-update-check"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:  # noqa: S310  # nosec B310 - http(s) only, checked above
            data = json.loads(response.read(512 * 1024))
    except urllib.error.HTTPError as exc:
        return None, "No release has been published yet" if exc.code == 404 else f"GitHub answered HTTP {exc.code}"
    except (urllib.error.URLError, OSError, ValueError):
        return None, "No response"
    if not isinstance(data, dict) or not data.get("tag_name"):
        return None, "Unexpected answer"
    return data, ""


def check_for_release() -> None:
    """Notify only: the answer is remembered in the settings, where the PHP panel reads it too."""
    found, error = _fetch(_setting("update_feed").strip() or FEED)
    data = _cached()
    if found:
        data = {"tag": str(found.get("tag_name", "")), "name": str(found.get("name") or ""),
                "url": str(found.get("html_url", "")), "notes": str(found.get("body") or ""),
                "published": str(found.get("published_at", ""))}
    data.update(checked=int(time.time()), error=error)
    Config.objects.update_or_create(namespace="core", key="update_latest",
                                    defaults={"value": json.dumps(data), "updated": timezone.now()})


def release(staff) -> dict:
    data, current = _cached(), version()
    newer = bool(data.get("tag")) and _setting("update_check") != "no" and _numbers(data["tag"]) > _numbers(current)
    checked = data.get("checked")
    return {"version": current, "latest": data.get("tag", ""), "available": newer, "url": data.get("url", ""),
            "checked": stamp(datetime.fromtimestamp(checked, UTC), staff) if checked else "", "error": data.get("error", "")}


# ---- information ---------------------------------------------------------------------------------------------

def _database() -> dict:
    out = {"name": connection.settings_dict["NAME"], "host": connection.settings_dict.get("HOST", ""),
           "schema_signature": _setting("schema_signature"), "version": "", "size_mib": None, "attachments_mib": None,
           "timezone": ""}
    if connection.vendor != "mysql":
        return out
    sizes = "SELECT COALESCE(SUM(data_length + index_length), 0) / 1048576 FROM information_schema.TABLES WHERE table_schema = %s"
    with connection.cursor() as cursor:
        cursor.execute("SELECT VERSION(), @@global.time_zone, @@system_time_zone")
        out["version"], zone, system_zone = cursor.fetchone()
        out["timezone"] = system_zone if zone == "SYSTEM" else zone
        cursor.execute(sizes, [out["name"]])
        out["size_mib"] = round(float(cursor.fetchone()[0]), 2)
        cursor.execute(sizes + " AND table_name = %s", [out["name"], f"{settings.OST_TABLE_PREFIX}file_chunk"])
        out["attachments_mib"] = round(float(cursor.fetchone()[0]), 2)
    return out


def _language_packs() -> list[dict]:
    out = []
    for path in sorted(Path(settings.OST_LANGUAGES_DIR).glob("*.phar")):
        try:
            manifest = (phar_member(path.read_bytes(), "MANIFEST.php") or b"").decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - one broken pack must not break the page
            log.warning("could not read the language pack %s", path.name)
            manifest = ""

        def value(key, manifest=manifest):
            found = re.search(rf"'{key}'\s*=>\s*'?([^',\n]*(?:, [^']*)?)'?,", manifest)
            return found.group(1) if found else ""

        out.append({"code": path.stem, "name": languages.describe(path.stem), "language": value("Language"),
                    "version": value("Version"), "for_version": value("Phrases-Version"), "built": value("Build-Date")})
    return out


def status(staff) -> dict:
    return {"server": {"python": platform.python_version(), "django": django.get_version()},
            "database": _database(), "helpdesk": release(staff), "languages": _language_packs()}
