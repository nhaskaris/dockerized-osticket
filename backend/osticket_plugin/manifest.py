"""plugin.json: who the plugin is and which settings an administrator fills in."""

from __future__ import annotations

import json
import re
from pathlib import Path

SETTING_TYPES = ("text", "textarea", "bool", "number", "choice", "secret")
ID = r"^[a-z][a-z0-9-]{1,38}[a-z0-9]$"
KEY = r"^[a-z][a-z0-9_]{0,39}$"

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["id", "name", "version"],
    "additionalProperties": False,
    "properties": {
        "id": {"type": "string", "pattern": ID},
        "name": {"type": "string", "minLength": 1, "maxLength": 100},
        "version": {"type": "string", "pattern": r"^[0-9]+(\.[0-9]+){0,2}$"},
        "description": {"type": "string", "maxLength": 1000},
        "author": {"type": "string", "maxLength": 100},
        "settings": {"type": "array", "maxItems": 40, "items": {
            "type": "object", "required": ["key", "type", "label"], "additionalProperties": False,
            "properties": {
                "key": {"type": "string", "pattern": KEY}, "type": {"enum": list(SETTING_TYPES)},
                "label": {"type": "string", "maxLength": 200}, "hint": {"type": "string", "maxLength": 500},
                "required": {"type": "boolean"}, "default": {},
                "choices": {"type": "object", "additionalProperties": {"type": "string"}},
            }}},
    },
}


class PluginError(Exception):
    pass


def load(directory: Path) -> dict:
    path = Path(directory) / "plugin.json"
    if not path.is_file():
        raise PluginError("plugin.json is missing")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PluginError(f"plugin.json is not valid JSON: {exc}") from None
    return validate(data)


def validate(data) -> dict:
    def text(obj, key, where, pattern=None, limit=1000, required=True):
        value = obj.get(key, "")
        if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
            raise PluginError(f"{where}{key}: a text of at most {limit} characters is required")
        if pattern and not re.match(pattern, value):
            raise PluginError(f"{where}{key}: {value!r} does not match {pattern}")

    if not isinstance(data, dict):
        raise PluginError("plugin.json must hold an object")
    if unknown := set(data) - set(SCHEMA["properties"]):
        raise PluginError(f"plugin.json: unknown keys {', '.join(sorted(unknown))}")
    text(data, "id", "", ID, 40)
    text(data, "name", "", limit=100)
    text(data, "version", "", r"^[0-9]+(\.[0-9]+){0,2}$", 20)
    text(data, "description", "", required=False)
    text(data, "author", "", limit=100, required=False)
    settings = data.get("settings", [])
    if not isinstance(settings, list) or len(settings) > 40:
        raise PluginError("settings: a list of at most 40 is required")
    seen = set()
    for number, item in enumerate(settings, 1):
        where = f"settings #{number}: "
        if not isinstance(item, dict):
            raise PluginError(where + "an object is required")
        if unknown := set(item) - set(SCHEMA["properties"]["settings"]["items"]["properties"]):
            raise PluginError(f"{where}unknown keys {', '.join(sorted(unknown))}")
        text(item, "key", where, KEY, 40)
        text(item, "label", where, limit=200)
        if item.get("type") not in SETTING_TYPES:
            raise PluginError(f"{where}type must be one of {', '.join(SETTING_TYPES)}")
        if item["type"] == "choice" and not (isinstance(item.get("choices"), dict) and item["choices"]):
            raise PluginError(where + 'a choice needs "choices": {"value": "Label"}')
        if item["key"] in seen:
            raise PluginError(f"{where}the key {item['key']} is used twice")
        seen.add(item["key"])
    return data
