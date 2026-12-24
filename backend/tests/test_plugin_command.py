from pathlib import Path

import pytest
from django.core.management import CommandError, call_command

from api import plugins

pytestmark = pytest.mark.django_db
STORAGE = Path(__file__).resolve().parent.parent / "plugins" / "storage-fs"


def test_the_folder_storage_plugin_is_installed_and_on(tmp_path, settings):
    settings.OST_PLUGINS_DIR = str(tmp_path)
    call_command("plugin", str(STORAGE), "--set", f"path={tmp_path}")
    row = plugins.all_rows()["storage-fs"]
    assert row["enabled"]
    assert [i["settings"]["path"] for i in row["instances"].values()] == [str(tmp_path)]
    call_command("plugin", str(STORAGE))
    assert len(plugins.all_rows()["storage-fs"]["instances"]) == 1


def test_a_folder_without_a_plugin_is_refused(tmp_path):
    with pytest.raises(CommandError):
        call_command("plugin", str(tmp_path))
