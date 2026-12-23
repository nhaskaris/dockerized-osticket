"""What the patches leave different from a fresh install and the backend cannot work with (PHP's upgrader leaves it so
too): missing tables and columns, columns stricter or narrower than today's, and the webhook table in its first shape."""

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


def webhooks() -> None:
    """The 1.18.5 patches made `event` and `is_active`; every version of the code reads `status`."""
    if "is_active" not in sql.columns("webhook"):
        return
    if "status" not in sql.columns("webhook"):
        sql.run("ALTER TABLE {webhook} ADD `status` tinyint unsigned NOT NULL DEFAULT 1 AFTER `id`")
    sql.run("UPDATE {webhook} SET `status`=`is_active`")
    sql.run("ALTER TABLE {webhook} DROP `is_active`, DROP `event`")


def misshapen() -> bool:
    """True for a database already at the newest version, as PHP left it, that the backend still cannot use fully."""
    return "is_active" in sql.columns("webhook") or "extra" not in sql.columns("thread_entry")


def align() -> None:
    webhooks()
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
