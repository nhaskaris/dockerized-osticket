"""The rows a fresh install starts with (api/install/seed.sql), for upgrade steps that add what old versions lacked.
Each wanted table is loaded beside the real one under the prefix + "zz_" and dropped afterwards."""

import re
from contextlib import contextmanager

from .. import install
from . import sql

TEMP = "zz_"


@contextmanager
def loaded(*names: str):
    prefix = re.escape(sql.table(""))
    wanted = re.compile(rf"(?:CREATE TABLE|INSERT INTO) `{prefix}(\w+)`")
    try:
        for statement in install.statements():
            if (found := wanted.match(statement)) and found[1] in names:
                sql.run_text(statement.replace(f"`{sql.table(found[1])}`", f"`{sql.table(TEMP + found[1])}`"))
        yield lambda name, where="1": sql.rows(f"SELECT * FROM {{{TEMP}{name}}} WHERE {where}")  # nosec B608
    finally:
        for name in names:
            sql.run(f"DROP TABLE IF EXISTS {{{TEMP}{name}}}")
