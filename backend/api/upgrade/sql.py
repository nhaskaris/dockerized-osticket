"""Raw SQL helpers for the upgrade: the tables are read and written at whatever version they are at that moment, so the
models (which describe the newest one) cannot be used."""

import re

from django.conf import settings
from django.db import connection


def table(name: str) -> str:
    return settings.OST_TABLE_PREFIX + name


def run(sql: str, params=None) -> int:
    """`{name}` in the text is the table with the site's prefix."""
    with connection.cursor() as cursor:
        cursor.execute(_named(sql, params), params)
        return cursor.lastrowid


def rows(sql: str, params=None) -> list[dict]:
    with connection.cursor() as cursor:
        cursor.execute(_named(sql, params), params)
        names = [c[0] for c in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def value(sql: str, params=None):
    found = rows(sql, params)
    return next(iter(found[0].values())) if found else None


def _named(sql: str, params) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: f"`{table(m[1])}`", sql)


def exists(name: str) -> bool:
    return table(name) in connection.introspection.table_names()


def columns(name: str) -> list[str]:
    if not exists(name):
        return []
    return [r["Field"] for r in rows(f"SHOW COLUMNS FROM {{{name}}}")]


def insert(name: str, data: dict) -> int:
    """Only the columns this version of the table has."""
    known = columns(name)
    data = {k: v for k, v in data.items() if k in known}
    names = ", ".join(f"`{k}`" for k in data)
    marks = ", ".join(["%s"] * len(data))
    return run(f"INSERT INTO {{{name}}} ({names}) VALUES ({marks})", list(data.values()))  # nosec B608


def split(text: str) -> list[str]:
    """Statements of a patch file: comments removed, cut at each ";" outside a quoted text."""
    text = re.sub(r"(?m)^\s*(?:#|--).*$", "", text)
    found, start, at, quote = [], 0, 0, ""
    while at < len(text):
        char = text[at]
        if quote:
            if char == "\\":
                at += 1
            elif char == quote:
                quote = ""
        elif char in "'\"`":
            quote = char
        elif text.startswith("/*", at):
            end = text.find("*/", at + 2)
            end = len(text) if end < 0 else end + 2
            text = text[:at] + " " + text[end:]
            continue
        elif char == ";":
            found.append(text[start:at])
            start = at + 1
        at += 1
    found.append(text[start:])
    return [s.strip() for s in found if s.strip()]


def script(text: str) -> None:
    with connection.cursor() as cursor:
        for statement in split(text.replace("%TABLE_PREFIX%", settings.OST_TABLE_PREFIX)):
            cursor.execute(statement)


def run_text(statement: str) -> None:
    """A statement as it is: no names filled in (its values may hold braces)."""
    with connection.cursor() as cursor:
        cursor.execute(statement)
