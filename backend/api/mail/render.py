import html
import re

PATTERN = re.compile(r"(?:%\{|%%7B)(.*?)(?:\}|%7D)", re.IGNORECASE)
BLACKLIST = {"passwd", "password", "authkey"}


class Raw(str):
    """Markup that is already safe to put into an HTML mail."""


def name_parts(full: str) -> dict:
    parts = full.split()
    first = parts[0] if parts else ""
    last = parts[-1] if len(parts) > 1 else ""
    return {"first": first, "last": last, "full": full, "short": f"{first} {last[:1]}.".strip() if last else first,
            "original": full, "formal": f"{first} {last}".strip()}


class NameValue(str):
    def __new__(cls, full: str):
        obj = super().__new__(cls, full)
        obj.parts = name_parts(full)
        return obj


def lookup(scope: dict, path: str):
    node = scope
    for tag in path.lower().split("."):
        if tag in BLACKLIST:
            return ""
        if isinstance(node, NameValue):
            node = node.parts.get(tag, "")
        elif isinstance(node, dict) and tag in node:
            node = node[tag]
        else:
            return ""
        if callable(node):
            node = node()
    return node


def render(template: str, scope: dict, *, is_html: bool = True) -> str:
    def replace(match: re.Match) -> str:
        value = lookup(scope, match.group(1).strip())
        if value is None:
            return ""
        text = str(value)
        return text if (isinstance(value, Raw) or not is_html) else html.escape(text)

    return PATTERN.sub(replace, template)
