"""Import a plugin folder as a package of its own name, so a new version loads next to the old one without a restart."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

from .manifest import PluginError


def load_module(directory: Path, name: str | None = None):
    directory = Path(directory).resolve()
    entry = directory / "plugin.py"
    if not entry.is_file():
        raise PluginError("plugin.py is missing")
    name = name or "ost_plugin_" + hashlib.sha256(str(directory).encode()).hexdigest()[:16]
    if name in sys.modules:
        return sys.modules[name]
    vendor = directory / "vendor"
    if vendor.is_dir() and str(vendor) not in sys.path:
        sys.path.append(str(vendor))
    spec = importlib.util.spec_from_file_location(name, entry, submodule_search_locations=[str(directory)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module


def handlers(module) -> dict[str, list]:
    """{"on:ticket.created": [functions], "check:ticket.before_create": [...]}"""
    found: dict[str, list] = {}
    for value in vars(module).values():
        for attribute, kind in (("__plugin_event__", "on"), ("__plugin_check__", "check"), ("__plugin_identify__", "identify"),
                                ("__plugin_challenge__", "challenge"), ("__plugin_storage__", "storage")):
            if callable(value) and (names := getattr(value, attribute, None)):
                for name in (names,) if isinstance(names, str) else names:
                    found.setdefault(f"{kind}:{name}", []).append(value)
    return found
