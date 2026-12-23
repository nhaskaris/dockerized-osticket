"""Brings the database of an older osTicket (1.6 on) to the version of api/install/seed.sql, as PHP's upgrader did:
the patch files of patches/ one after another, each with its data step (tasks.py) and its cleanup file."""

import hashlib
from pathlib import Path

from django.db import DatabaseError, connection

from ..install import SCHEMA_SIGNATURE
from . import align, sql, tasks

PATCHES = Path(__file__).with_name("patches")


class UpgradeError(Exception):
    pass


def signature() -> str | None:
    """Where the database is: the newer versions keep it as a setting, 1.7 as a column, 1.6 not at all."""
    known = sql.columns("config")
    if "namespace" in known:
        found = sql.value("SELECT value FROM {config} WHERE namespace='core' AND `key`='schema_signature'")
    elif "schema_signature" in known:
        found = sql.value("SELECT schema_signature FROM {config} WHERE id=1")
    elif "ostversion" in known:
        version = sql.value("SELECT ostversion FROM {config} WHERE id=1")
        found = hashlib.md5(version.encode(), usedforsecurity=False).hexdigest()
    else:
        found = None
    return found or None


def path() -> list[Path]:
    """The patches still to apply, in order."""
    at = signature()
    if at is None:
        raise UpgradeError("there is no osTicket in this database")
    found = []
    while not SCHEMA_SIGNATURE.startswith(at[:8]):
        step = sorted(PATCHES.glob(f"{at[:8]}-*.patch.sql"))
        if len(step) != 1:
            raise UpgradeError(f"this database is at a version that cannot be upgraded (schema {at[:8]})")
        found.append(step[0])
        at = step[0].name[9:17]
    return found


def pending() -> str | None:
    """A step whose tables were changed but whose data step did not finish."""
    if not sql.exists("upgrade_step"):
        return None
    return sql.value("SELECT step FROM {upgrade_step} LIMIT 1")


def needed() -> bool:
    return bool(pending() or path() or align.misshapen())


def upgrade(say=lambda text: None) -> list[str]:
    """Returns the warnings the person should read."""
    warnings: list[str] = []
    with connection.cursor() as cursor:
        cursor.execute("SELECT @@SESSION.sql_mode")
        mode = cursor.fetchone()[0]
        cursor.execute("SET SESSION sql_mode=''")  # as PHP's upgrader: old tables rely on it
    try:
        if step := pending():
            if signature()[:8] != step[9:17]:
                raise UpgradeError(f"step {step} stopped while changing the tables: restore the backup and run again")
            _finish(step, warnings)
        steps = path()
        for number, patch in enumerate(steps, 1):
            step = patch.name[:17]
            say(f"{number}/{len(steps)} {step}")
            sql.run("CREATE TABLE IF NOT EXISTS {upgrade_step} (step char(17) NOT NULL PRIMARY KEY)")
            sql.run("REPLACE INTO {upgrade_step} VALUES (%s)", [step])
            _script(patch)
            _finish(step, warnings)
        align.align()
        if steps:
            tasks.finish(warnings.append)
        sql.run("DROP TABLE IF EXISTS {upgrade_step}")
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SET SESSION sql_mode=%s", [mode])
    return warnings


def _script(file: Path) -> None:
    try:
        sql.script(file.read_text(encoding="utf-8", errors="replace"))
    except DatabaseError as exc:
        raise UpgradeError(f"{file.name}: {exc}. Restore the backup, fix the cause and run again.") from exc


def _finish(step: str, warnings: list[str]) -> None:
    if task := tasks.TASKS.get(step[:8]):
        try:
            task(warnings.append)
        except DatabaseError as exc:  # the tables are changed already, so the next run starts at this data step
            raise UpgradeError(f"data step {step}: {exc}. Fix the cause and run again.") from exc
    cleanup = PATCHES / f"{step}.cleanup.sql"
    if cleanup.exists():
        # as PHP: a cleanup removes what may already be gone, so its errors do not stop the upgrade
        for statement in sql.split(cleanup.read_text(encoding="utf-8", errors="replace")):
            try:
                sql.script(statement)
            except DatabaseError:
                pass
    sql.run("DELETE FROM {upgrade_step}")
