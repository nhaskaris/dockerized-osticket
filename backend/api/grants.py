"""What the backend's database user needs. osTicket owns the schema, so this user gets SELECT everywhere and write rights
only on the tables (and, for the staff table, the columns) the code writes to; never root, never DDL.

This list is the one place to change when a feature writes somewhere new. `manage.py check_grants` compares it with what
the database user has, `manage.py check_grants --sql` prints the GRANT statements, and a test fails when the code writes
to something that is not listed here."""

import re
from dataclasses import dataclass

READ = "SELECT"
ALL_WRITES = ("INSERT", "UPDATE", "DELETE")

# table (without the prefix) -> the privileges on the whole table
TABLES: dict[str, tuple[str, ...]] = {
    "api_key": ALL_WRITES,
    "attachment": ("INSERT", "DELETE"),
    "audit": ("INSERT",),
    "canned_response": ALL_WRITES,
    "department": ALL_WRITES,
    "config": ALL_WRITES,
    "content": ALL_WRITES,
    "draft": ("DELETE",),
    "list": ALL_WRITES,
    "list_items": ALL_WRITES,
    "ticket_status": ALL_WRITES,
    "form": ALL_WRITES,
    "form_field": ALL_WRITES,
    "schedule": ALL_WRITES,
    "schedule_entry": ALL_WRITES,
    "email_account": ALL_WRITES,
    "faq": ALL_WRITES,
    "faq_category": ALL_WRITES,
    "faq_topic": ("INSERT", "DELETE"),
    "file": ("INSERT", "DELETE"),
    "file_chunk": ("INSERT", "DELETE"),
    "email": ALL_WRITES,
    "email_template": ALL_WRITES,
    "email_template_group": ALL_WRITES,
    "filter": ALL_WRITES,
    "help_topic": ALL_WRITES,
    "help_topic_form": ALL_WRITES,
    "filter_action": ALL_WRITES,
    "filter_rule": ALL_WRITES,
    "form_entry": ALL_WRITES,
    "form_entry_values": ALL_WRITES,
    "lock": ALL_WRITES,
    "note": ("INSERT",),
    "organization": ALL_WRITES,
    "organization__cdata": ALL_WRITES,
    "issue": ALL_WRITES,
    "issue_service": ALL_WRITES,
    "issue_subscriber": ALL_WRITES,
    "issue_update": ALL_WRITES,
    "service": ALL_WRITES,
    "queue": ALL_WRITES,
    "queue_column": ("INSERT", "UPDATE"),
    "queue_sort": ("INSERT", "UPDATE"),
    "queue_columns": ALL_WRITES,
    "queue_config": ("DELETE",),
    "queue_export": ALL_WRITES,
    "queue_sorts": ALL_WRITES,
    "role": ALL_WRITES,
    "sequence": ("UPDATE",),
    "sla": ALL_WRITES,
    "staff": ("INSERT", "DELETE"),
    "staff_dept_access": ALL_WRITES,
    "syslog": ("INSERT", "DELETE"),
    "task": ALL_WRITES,
    "task__cdata": ALL_WRITES,
    "team": ALL_WRITES,
    "team_member": ALL_WRITES,
    "thread": ALL_WRITES,
    "thread_collaborator": ALL_WRITES,
    "thread_entry": ALL_WRITES,
    "thread_entry_email": ("INSERT", "DELETE"),
    "thread_entry_merge": ALL_WRITES,
    "thread_event": ("INSERT", "UPDATE"),
    "thread_referral": ("INSERT", "DELETE"),
    "ticket": ALL_WRITES,
    "ticket__cdata": ALL_WRITES,
    "translation": ("INSERT", "UPDATE"),
    "user": ALL_WRITES,
    "user__cdata": ALL_WRITES,
    "user_account": ALL_WRITES,
    "user_email": ALL_WRITES,
    "webhook": ALL_WRITES,
    "webhook_delivery": ALL_WRITES,
}

# table -> privilege -> the only columns it may touch. For the staff table these include what grants access (isadmin,
# isactive, permissions, department): the agents screen needs them, and only administrators reach it.
COLUMNS: dict[str, dict[str, tuple[str, ...]]] = {
    "staff": {"UPDATE": (
        "assigned_only", "auto_refresh_rate", "backend", "change_passwd", "default_paper_size", "default_signature_type",
        "dept_id", "email", "extra", "firstname", "isactive", "isadmin", "lang", "lastname", "locale", "max_page_size",
        "mobile", "notes", "onvacation", "passwd", "passwdreset", "permissions", "phone", "phone_ext", "role_id", "signature",
        "timezone", "updated", "username")},
}


@dataclass(frozen=True)
class Need:
    privilege: str
    table: str | None  # None: the whole database
    column: str | None = None


def needs() -> list[Need]:
    out = [Need(READ, None)]
    for table, privileges in TABLES.items():
        out += [Need(p, table) for p in privileges]
    for table, by_privilege in COLUMNS.items():
        for privilege, columns in by_privilege.items():
            out += [Need(privilege, table, c) for c in columns]
    return out


def covered_by_list(table: str, privilege: str, columns: set[str]) -> bool:
    """True when a write the code does is allowed by the lists above (used by the test that watches the code)."""
    if privilege in TABLES.get(table, ()):
        return True
    allowed = COLUMNS.get(table, {}).get(privilege)
    return bool(allowed) and columns <= set(allowed)


# ---- what the database user has -------------------------------------------------------------------------------------

LINE = re.compile(r"^GRANT (?P<privileges>.+?) ON (?P<target>.+?) TO ", re.DOTALL)
PRIVILEGE = re.compile(r"\s*([A-Z][A-Z ]*?)\s*(?:\(([^)]*)\))?\s*(?:,|$)")


def _names(text: str) -> list[str]:
    return [part.strip().strip("`").replace("\\", "") for part in text.split(",") if part.strip()]


def parse(lines: list[str], database: str, prefix: str) -> "Held":
    held = Held()
    for line in lines:
        match = LINE.match(line)
        if not match:
            continue
        target = match["target"].replace("\\_", "_").replace("\\%", "%")
        db, _, table = target.partition(".")
        db, table = db.strip("`"), table.strip("`")
        if db != "*" and db != database:
            continue
        scope = "global" if db == "*" else ("database" if table == "*" else "table")
        if scope == "table" and not table.startswith(prefix):
            continue
        short = table[len(prefix):] if scope == "table" else None
        for item in PRIVILEGE.finditer(match["privileges"] + ","):
            name = item.group(1).strip().upper()
            if not name:
                continue
            columns = _names(item.group(2)) if item.group(2) else None
            held.add(scope, name, short, columns)
    return held


class Held:
    def __init__(self):
        self.everything = False  # ALL PRIVILEGES on the database or globally
        self.database: set[str] = set()
        self.table: dict[str, set[str]] = {}
        self.column: dict[tuple[str, str], set[str]] = {}

    def add(self, scope: str, privilege: str, table: str | None, columns: list[str] | None) -> None:
        if privilege == "USAGE":
            return
        if privilege.startswith("ALL") and scope in ("global", "database"):
            self.everything = True
        elif scope in ("global", "database"):
            self.database.add(privilege)
        elif columns:
            self.column.setdefault((table, privilege), set()).update(columns)
        else:
            self.table.setdefault(table, set()).add(privilege)

    def has(self, need: Need) -> bool:
        if self.everything or need.privilege in self.database:
            return True
        if need.table is None:
            return False
        if need.privilege in self.table.get(need.table, ()):
            return True
        return need.column is not None and need.column in self.column.get((need.table, need.privilege), ())


def missing(held: Held) -> list[Need]:
    return [n for n in needs() if not held.has(n)]


# ---- GRANT statements ------------------------------------------------------------------------------------------------

# Tables the setup of osTicket does not make, with the definition of the PHP plugin that used to.
CREATED = {"audit": """CREATE TABLE IF NOT EXISTS {name} (
  `id` int(10) unsigned NOT NULL AUTO_INCREMENT,
  `object_type` char(1) NOT NULL DEFAULT '',
  `object_id` int(10) unsigned NOT NULL,
  `event_id` int(11) unsigned DEFAULT NULL,
  `staff_id` int(10) unsigned NOT NULL DEFAULT '0',
  `user_id` int(10) unsigned NOT NULL DEFAULT '0',
  `data` text,
  `ip` varchar(64) DEFAULT NULL,
  `timestamp` datetime NOT NULL,
  PRIMARY KEY (`id`),
  KEY `staff_id` (`staff_id`),
  KEY `object_type` (`object_type`,`object_id`)
) CHARSET=utf8;"""}

def quote(identifier: str) -> str:
    return "`" + identifier.replace("`", "``") + "`"


def account(user: str, host: str) -> str:
    return "'" + user.replace("\\", "\\\\").replace("'", "''") + "'@'" + host.replace("'", "''") + "'"


def statements(wanted: list[Need], database: str, prefix: str, user: str, host: str) -> list[str]:
    """One GRANT per table (and privilege list), column grants collected into one list per privilege."""
    who, out = account(user, host), []
    if any(n.table is None for n in wanted):
        out.append(f"GRANT {READ} ON {quote(database)}.* TO {who};")
    whole: dict[str, list[str]] = {}
    columns: dict[tuple[str, str], list[str]] = {}
    for need in wanted:
        if need.table is None:
            continue
        if need.column:
            columns.setdefault((need.table, need.privilege), []).append(need.column)
        else:
            whole.setdefault(need.table, []).append(need.privilege)
    for table, privileges in whole.items():
        if table in CREATED:
            out.append(CREATED[table].format(name=f"{quote(database)}.{quote(prefix + table)}"))
        out.append(f"GRANT {', '.join(privileges)} ON {quote(database)}.{quote(prefix + table)} TO {who};")
    for (table, privilege), cols in columns.items():
        listed = ", ".join(quote(c) for c in sorted(cols))
        out.append(f"GRANT {privilege} ({listed}) ON {quote(database)}.{quote(prefix + table)} TO {who};")
    return out
