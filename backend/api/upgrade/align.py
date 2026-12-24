"""What the patches leave different from a fresh install and the backend cannot work with (PHP's upgrader leaves it so
too): missing tables and columns, and columns stricter or narrower than today's."""

import re

from .. import install
from . import sql


def fresh() -> dict[str, tuple[str, dict[str, str]]]:
    """Of each table of a fresh install: the statement that creates it, and each column's definition."""
    prefix = re.escape(sql.table(""))
    found = {}
    for statement in install.statements():
        if match := re.match(rf"CREATE TABLE `{prefix}(\w+)`", statement):
            found[match[1]] = (statement, dict(re.findall(r"(?m)^  `(\w+)` (.+?),?$", statement)))
    return found


def _looser(now: dict, wanted: str) -> bool:
    """Only changes that cannot lose data: allowing NULL, or a longer number or address."""
    kind, want = now["Type"].split("(")[0].split()[0], wanted.split("(")[0].split()[0]
    if now["Null"] == "NO" and "NOT NULL" not in wanted and now["Key"] != "PRI":
        return True
    if kind == "tinyint" and want == "int":
        return True
    size = re.compile(r"varchar\((\d+)\)")
    old, new = size.match(now["Type"]), size.match(wanted)
    return bool(old and new and int(new[1]) > int(old[1]))


def misshapen() -> bool:
    """True for a database already at the newest version, as PHP left it, that the backend still cannot use fully."""
    return "extra" not in sql.columns("thread_entry")


def align() -> None:
    for name, (create, wanted) in fresh().items():
        if not sql.exists(name):
            sql.run_text(create)
            continue
        have = {r["Field"]: r for r in sql.rows(f"SHOW COLUMNS FROM {{{name}}}")}
        for column, definition in wanted.items():
            if column not in have:
                sql.run_text(f"ALTER TABLE `{sql.table(name)}` ADD `{column}` {definition}")
            elif _looser(have[column], definition):
                sql.run_text(f"ALTER TABLE `{sql.table(name)}` MODIFY `{column}` {definition}")
