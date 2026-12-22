"""python -m osticket_plugin inspect|test|pack <plugin folder>"""

from __future__ import annotations

import json
import sys
import traceback
import unittest
import zipfile
from pathlib import Path

from .loading import handlers, load_module
from .manifest import PluginError, load


def inspect(directory: Path) -> dict:
    manifest = load(directory)
    try:
        found = handlers(load_module(directory))
    except PluginError:
        raise
    except BaseException as exc:
        where = traceback.extract_tb(exc.__traceback__)[-1]
        line = f"{Path(where.filename).name} line {exc.lineno if isinstance(exc, SyntaxError) else where.lineno}"
        raise PluginError(f"plugin.py does not load ({line}): {type(exc).__name__}: {exc}") from None
    if not found:
        raise PluginError("plugin.py has no @on(...) or @check(...) function, so it would never run")
    return {"manifest": manifest, "events": sorted(k.split(":", 1)[1] for k in found if k.startswith("on:")),
            "checks": sorted(k.split(":", 1)[1] for k in found if k.startswith("check:"))}


def pack(directory: Path) -> Path:
    target = directory.resolve().parent / f"{load(directory)['id']}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.rglob("*")):
            parts = path.relative_to(directory).parts
            if path.is_file() and "__pycache__" not in parts and parts[0] not in ("tests", "osticket_plugin", ".git") \
                    and path.name not in (".DS_Store", "AGENTS.md", "plugin.schema.json"):
                archive.write(path, "/".join(parts))
    return target


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("inspect", "test", "pack"):
        print(__doc__)
        return 2
    command, directory = argv[0], Path(argv[1])
    sys.dont_write_bytecode = True
    try:
        found = inspect(directory)
        if command == "inspect":
            print(json.dumps(found))
            return 0
        if (directory / "tests").is_dir():
            sys.path.insert(0, str(directory.resolve()))
            suite = unittest.defaultTestLoader.discover(str(directory / "tests"), top_level_dir=str(directory / "tests"))
            if not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful():
                return 1
        if command == "pack":
            print(f"Upload this file: {pack(directory)}")
        else:
            print(f"OK: events {found['events']}, checks {found['checks']}")
        return 0
    except PluginError as exc:
        print(json.dumps({"error": str(exc)}) if command == "inspect" else f"Problem: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
