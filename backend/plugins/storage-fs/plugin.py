import os
import tempfile
from pathlib import Path

from osticket_plugin import storage


def path_of(key, settings):
    if not key or key.startswith(".") or "/" in key or "\\" in key:
        raise ValueError("Not a file key")
    base = Path(str(settings.get("path") or ""))
    if not base.is_absolute() or not base.is_dir():
        raise ValueError(f"The folder {base} does not exist")
    return base / key[0] / key


@storage("F", "Filesystem")
class Folder:
    def read(self, key, attrs, settings):
        return path_of(key, settings).read_bytes()

    def write(self, key, data, settings):
        target = path_of(key, settings)
        target.parent.mkdir(mode=0o751, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=target.parent)
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.chmod(temporary, 0o640)
        os.replace(temporary, target)

    def delete(self, key, attrs, settings):
        path_of(key, settings).unlink(missing_ok=True)
