from io import StringIO
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.utils import timezone

from api import plugins
from api.i18n import resolve
from osticket.models import Plugin, PluginInstance
from tests.test_signin import set_config

pytestmark = pytest.mark.django_db


def old_plugin(name, values, *, flags=1):
    now = timezone.now()
    plugin = Plugin.objects.create(name=name, install_path=f"plugins/{name}"[:60], isphar=0, isactive=1, version="1", installed=now)
    instance = PluginInstance.objects.create(plugin_id=plugin.pk, flags=flags, name=name, created=now, updated=now)
    for key, value in values.items():
        set_config(f"plugin.{plugin.pk}.instance.{instance.pk}", key, value)


def carry():
    out, err = StringIO(), StringIO()
    call_command("carry_plugins", str(Path(settings.BASE_DIR) / "plugins"), stdout=out, stderr=err)
    assert err.getvalue() == ""
    return out.getvalue()


def stored(plugin_id):
    row = plugins.all_rows()[plugin_id]
    (instance,) = row["instances"].values()
    return row, instance


def test_the_settings_of_the_php_plugins_are_carried_over(settings, tmp_path):
    settings.OST_PLUGINS_DIR, settings.OST_SECRET_SALT = str(tmp_path), "test-salt"
    old_plugin("Cloudflare Turnstile", {"cf-site-key": "site", "cf-secret-key": "hidden", "protect-agent-login": "1"})
    old_plugin("Project Head Collaborator Sync", {"project_list": "3", "enabled": "1", "suppress_collaborator_notifications": "1"},
               flags=0)
    assert carry().count("installed with its settings") == 2

    row, instance = stored("turnstile")
    assert row["enabled"] and instance["enabled"]
    assert plugins.opened_settings("turnstile", row, instance["settings"])["secret_key"] == "hidden"
    assert instance["settings"]["secret_key"] != "hidden"
    assert instance["settings"]["scope_agent"] is True and instance["settings"]["scope_user"] is False
    sync = stored("project-head-sync")[1]
    assert sync["enabled"] is False and sync["settings"]["inactive"] is True and sync["settings"]["project_list"] == "3"
    assert carry().count("was already installed") == 2


def test_the_default_language_stays_first_when_the_secondary_list_repeats_it():
    set_config("core", "system_language", "el")
    set_config("core", "secondary_langs", "en_US,el")
    assert resolve.enabled() == ["el", "en_US"]
