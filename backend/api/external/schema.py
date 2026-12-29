"""The tables and columns this fork adds that PHP only makes when a feature is first used, so a database PHP never did
that on (a new install, an upgrade) lacks them."""

from django.conf import settings
from django.db import connection

TABLES = {
    "service": "`id` int unsigned NOT NULL AUTO_INCREMENT, `name` varchar(120) NOT NULL, `description` varchar(255) NOT NULL DEFAULT '', "
               "`state` varchar(16) NOT NULL DEFAULT 'operational', `sort` int NOT NULL DEFAULT 0, `updated` datetime NOT NULL, "
               "PRIMARY KEY (`id`), UNIQUE KEY `name` (`name`)",
    "issue": "`id` int unsigned NOT NULL AUTO_INCREMENT, `title` varchar(200) NOT NULL, `description` text, "
             "`severity` varchar(16) NOT NULL DEFAULT 'minor', `stage` varchar(16) NOT NULL DEFAULT 'investigating', "
             "`staff_id` int unsigned NOT NULL DEFAULT 0, `created` datetime NOT NULL, `updated` datetime NOT NULL, "
             "`resolved` datetime DEFAULT NULL, PRIMARY KEY (`id`), KEY `stage` (`stage`), KEY `created` (`created`)",
    "issue_update": "`id` int unsigned NOT NULL AUTO_INCREMENT, `issue_id` int unsigned NOT NULL, "
                    "`staff_id` int unsigned NOT NULL DEFAULT 0, `body` text NOT NULL, `is_public` tinyint(1) NOT NULL DEFAULT 1, "
                    "`stage` varchar(16) DEFAULT NULL, `created` datetime NOT NULL, PRIMARY KEY (`id`), KEY `issue_id` (`issue_id`)",
    "issue_service": "`issue_id` int unsigned NOT NULL, `service_id` int unsigned NOT NULL, PRIMARY KEY (`issue_id`,`service_id`)",
    "issue_subscriber": "`id` int unsigned NOT NULL AUTO_INCREMENT, `email` varchar(255) NOT NULL, "
                        "`issue_id` int unsigned NOT NULL DEFAULT 0, `service_id` int unsigned NOT NULL DEFAULT 0, "
                        "`token` char(32) NOT NULL, `confirmed` tinyint(1) NOT NULL DEFAULT 0, `created` datetime NOT NULL, "
                        "PRIMARY KEY (`id`), UNIQUE KEY `sub` (`email`,`issue_id`,`service_id`), KEY `token` (`token`)",
}
CHECK_COLUMNS = {
    "check_type": "varchar(12) NOT NULL DEFAULT ''", "check_target": "varchar(255) NOT NULL DEFAULT ''",
    "check_expect": "varchar(16) NOT NULL DEFAULT ''", "check_token": "char(32) NOT NULL DEFAULT ''",  # nosec B105
    "check_auto": "tinyint(1) NOT NULL DEFAULT 0", "auto_state": "tinyint(1) NOT NULL DEFAULT 0",
    "check_ok": "tinyint(1) DEFAULT NULL", "check_fails": "int unsigned NOT NULL DEFAULT 0",
    "check_msg": "varchar(255) NOT NULL DEFAULT ''", "check_last": "datetime DEFAULT NULL", "last_beat": "datetime DEFAULT NULL",
}
SCOPES = "read,assign,meta,manage"
COLUMNS = {
    "expires": "datetime NULL DEFAULT NULL", "last_used": "datetime NULL DEFAULT NULL", "last_ip": "varchar(64) NULL DEFAULT NULL",
    "uses": "int unsigned NOT NULL DEFAULT 0", "extra_ips": "text NULL", "dept_ids": "varchar(255) NULL DEFAULT NULL",
    "topic_ids": "varchar(255) NULL DEFAULT NULL", "scopes": "varchar(255) NULL DEFAULT NULL",
    "rate_limit": "int unsigned NULL DEFAULT NULL", "win_start": "int unsigned NOT NULL DEFAULT 0",
    "win_count": "int unsigned NOT NULL DEFAULT 0", "key_prefix": "varchar(12) NULL DEFAULT NULL",
    "old_key": "varchar(255) NULL DEFAULT NULL", "old_until": "datetime NULL DEFAULT NULL",
}


def _add_columns(cursor, name: str, columns: dict) -> list[str]:
    table = settings.OST_TABLE_PREFIX + name
    have = {column.name for column in connection.introspection.get_table_description(cursor, table)}
    missing = [column for column in columns if column not in have]
    for column in missing:
        cursor.execute(f"ALTER TABLE {connection.ops.quote_name(table)} ADD `{column}` {columns[column]}")
    return missing


def complete() -> bool:
    """Makes what is missing; returns whether anything was."""
    with connection.cursor() as cursor:
        have = set(connection.introspection.table_names(cursor))
        made = [name for name in TABLES if settings.OST_TABLE_PREFIX + name not in have]
        for name in made:
            table = connection.ops.quote_name(settings.OST_TABLE_PREFIX + name)
            cursor.execute(f"CREATE TABLE IF NOT EXISTS {table} ({TABLES[name]}) DEFAULT CHARSET=utf8mb4")
        added = _add_columns(cursor, "service", CHECK_COLUMNS)
        keys = _add_columns(cursor, "api_key", COLUMNS)
        if "scopes" in keys:  # keys made before scopes existed keep what they could do
            table = connection.ops.quote_name(settings.OST_TABLE_PREFIX + "api_key")
            cursor.execute(f"UPDATE {table} SET scopes=%s", [SCOPES])  # noqa: S608  # nosec B608
    return bool(made or added or keys)
