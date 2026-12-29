from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api.problems import Problem
from osticket.models import Config, FormField, Plugin, PluginInstance

from .plugin import install


def _on(values: dict, key: str) -> bool:
    return values.get(key, "") not in ("", "0")


def _turnstile(values):
    return {"site_key": values.get("cf-site-key", ""), "secret_key": values.get("cf-secret-key", ""),
            "scope_agent": _on(values, "protect-agent-login"), "scope_user": _on(values, "protect-client-login"),
            "scope_status": _on(values, "protect-status-subscribe"),
            # the PHP guarded a guest's ticket only where the form had its field, and never these two
            "scope_guest_ticket": FormField.objects.filter(type="turnstile").exists(),
            "scope_register": False, "scope_reset": False}


def _project_head(values):
    keys = ("project_field_name", "project_list", "head_email_property")
    return {key: values[key] for key in keys if values.get(key)} | {"inactive": _on(values, "suppress_collaborator_notifications")}


# the PHP plugin's name -> our folder, how its settings read
KNOWN = {"Cloudflare Turnstile": ("turnstile", _turnstile), "Help Desk Audit": ("audit", lambda values: {}),
         "Project Head Collaborator Sync": ("project-head-sync", _project_head)}


class Command(BaseCommand):
    help = "After moving from the PHP: installs the new versions of the plugins that were in use, with their settings."

    def add_arguments(self, parser):
        parser.add_argument("source", help="the folder with the bundled plugins")

    def handle(self, *args, source, **options):
        for old in Plugin.objects.filter(isactive=1, name__in=KNOWN).order_by("pk"):
            folder, convert = KNOWN[old.name]
            instances = list(PluginInstance.objects.filter(plugin_id=old.pk).order_by("pk"))
            chosen = next((i for i in instances if i.flags & 1), instances[0] if instances else None)
            if chosen is None:
                continue
            namespace = f"plugin.{old.pk}.instance.{chosen.pk}"
            values = {k: v or "" for k, v in Config.objects.filter(namespace=namespace).values_list("key", "value")}
            enabled = bool(chosen.flags & 1) and values.get("enabled", "1") != "0"
            try:
                _, fresh = install(Path(source) / folder, convert(values), enabled=enabled)
            except (Problem, CommandError, ValueError) as exc:
                self.stderr.write(f"  ⚠ {old.name}: not carried over ({getattr(exc, 'detail', exc)}). Set it up by hand.")
                continue
            state = "installed with its settings" if fresh else "was already installed"
            self.stdout.write(f"  ✓ {old.name}: {state}{'' if enabled else ' (switched off, as before)'}")
