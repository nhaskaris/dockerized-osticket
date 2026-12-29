import hashlib
import shutil
import tempfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api import admin_plugins, plugins
from api.problems import Problem


class Command(BaseCommand):
    help = "Installs a plugin from its folder and switches it on, for the update and migration scripts."

    def add_arguments(self, parser):
        parser.add_argument("folder", help="the folder with plugin.json and plugin.py")
        parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="a text setting of the plugin")

    def handle(self, *args, folder, **options):
        try:
            plugin_id, fresh = install(folder, dict(item.split("=", 1) for item in options["set"]), enabled=True)
        except (Problem, ValueError) as exc:
            raise CommandError(str(getattr(exc, "detail", exc))) from None
        self.stdout.write(f"{plugin_id} installed and switched on." if fresh else f"{plugin_id} is already installed; nothing changed.")


def install(folder, settings: dict, *, enabled: bool) -> tuple[str, bool]:
    """Install the plugin of a folder with one instance. An installed one is left as it is."""
    files = {name: Path(folder) / name for name in ("plugin.json", "plugin.py")}
    if not all(path.is_file() for path in files.values()):
        raise CommandError(f"No plugin in {folder}")
    digest = hashlib.sha256(b"".join(path.read_bytes() for path in files.values())).hexdigest()[:24]
    with tempfile.TemporaryDirectory() as scratch:
        for name, path in files.items():
            shutil.copy(path, Path(scratch) / name)
        found = admin_plugins.inspect(Path(scratch))
        plugin_id = found["manifest"]["id"]
        if plugin_id in plugins.all_rows():
            return plugin_id, False
        shutil.copytree(scratch, plugins.directory(plugin_id, digest), dirs_exist_ok=True)
    admin_plugins.register(plugin_id, digest, found)
    admin_plugins.save_instance(plugin_id, None, {"name": found["manifest"]["name"], "enabled": enabled, "settings": settings})
    plugins.update(plugin_id, lambda row: row.update(enabled=True))
    return plugin_id, True
