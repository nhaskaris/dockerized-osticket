"""The data steps of the upgrade, keyed by the version their patch starts from (PHP: upgrader/streams/core/*.task.php).
Each gets `warn(text)` for what the person has to do by hand."""

import hashlib
import html
import json
import mimetypes
import os
from datetime import datetime
from pathlib import Path

from ..mail.secrets import decrypt, encrypt, secret_salt
from . import seed, sql

TASKS = {}
CHUNK = 256 * 1024


def task(start: str):
    def add(function):
        TASKS[start] = function
        return function
    return add


def now() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def setting(key: str, default=None, namespace: str = "core"):
    found = sql.rows("SELECT value FROM {config} WHERE namespace=%s AND `key`=%s", [namespace, key])
    return found[0]["value"] if found else default


def put_setting(key: str, value, namespace: str = "core") -> None:
    # a change also moves `updated`, as PHP did (date_formats below reads it)
    sql.run("INSERT INTO {config} (namespace, `key`, value) VALUES (%s, %s, %s) "
            "ON DUPLICATE KEY UPDATE updated=IF(value=VALUES(value), updated, NOW()), value=VALUES(value)",
            [namespace, key, str(value)])


def perms(text) -> dict:
    try:
        found = json.loads(text) if text else {}
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _json(data) -> str:
    return json.dumps(data, separators=(",", ":"))


def add_seed_rows(name: str, found: list[dict], drop=("id",), **change) -> list[tuple[dict, int]]:
    dated = []
    for row in found:
        data = {k: v for k, v in row.items() if k not in drop} | change
        data |= {k: now() for k in ("created", "updated") if k in data and data[k] is None}
        dated.append((row, sql.insert(name, data)))
    return dated


# --- 1.6 and 1.7 ----------------------------------------------------------------------------------------------------------

@task("98ae1ed2")
def api_keys(warn):
    old = sql.rows("SELECT api_whitelist, api_key FROM {config} WHERE id=1")
    if not old:
        return
    for ip in filter(None, (x.strip() for x in (old[0]["api_whitelist"] or "").split(","))):
        inner = hashlib.md5(str(old[0]["api_key"]).encode(), usedforsecurity=False).hexdigest()
        key = hashlib.md5((ip + inner).encode(), usedforsecurity=False).hexdigest().upper()
        sql.insert("api_key", {"created": now(), "updated": now(), "isactive": 1, "ipaddr": ip, "apikey": key})


@task("435c62c3")
def group_departments(warn):
    for group in sql.rows("SELECT group_id, dept_access FROM {groups}"):
        for dept in filter(None, (x.strip() for x in (group["dept_access"] or "").split(","))):
            sql.run("INSERT IGNORE INTO {group_dept_access} (dept_id, group_id) VALUES (%s, %s)", [dept, group["group_id"]])


@task("15b30765")
def attachments_from_disk(warn):
    """1.6 kept attachments as files; they move into the database. OST_UPGRADE_ATTACHMENTS is where they are now."""
    found = sql.rows("SELECT attach_id, file_name, file_key, t.created FROM {ticket_attachment} a "
                     "INNER JOIN {ticket} t ON t.ticket_id=a.ticket_id WHERE NOT file_id")
    if not found:
        return
    folder = os.environ.get("OST_UPGRADE_ATTACHMENTS") or sql.value("SELECT upload_dir FROM {config} WHERE id=1")
    missing = 0
    for row in found:
        name = f"{row['file_key']}_{row['file_name']}"
        month = row["created"].strftime("%m%y") if row["created"] else ""
        places = [Path(folder or "", name), Path(folder or "", month, name)]
        source = next((p for p in places if folder and Path(folder).resolve() in p.resolve().parents and p.is_file()), None)
        if source is None:
            missing += 1
            continue
        data = source.read_bytes()
        key = hashlib.md5(data + name.encode(), usedforsecurity=False).hexdigest()
        file_id = sql.insert("file", {"bk": "D", "name": row["file_name"], "size": len(data), "hash": key, "key": key,
                                      "type": mimetypes.guess_type(row["file_name"])[0] or "application/octet-stream",
                                      "created": datetime.utcfromtimestamp(source.stat().st_mtime).replace(microsecond=0)})
        for chunk in range(0, max(len(data), 1), CHUNK):
            sql.insert("file_chunk", {"file_id": file_id, "chunk_id": chunk // CHUNK, "filedata": data[chunk:chunk + CHUNK]})
        sql.run("UPDATE {ticket_attachment} SET file_id=%s WHERE attach_id=%s", [file_id, row["attach_id"]])
    if missing:
        warn(f"{missing} of {len(found)} old attachments were not found in {folder or 'the upload folder'} and are not "
             "in the database. Set OST_UPGRADE_ATTACHMENTS to the folder that holds them before upgrading.")


@task("8aeda901")
def forget_old_mail_passwords(warn):
    """1.7 locked them with a cipher (Rijndael-256) that nothing current can open."""
    if sql.value("SELECT COUNT(*) FROM {email} WHERE userpass <> ''"):
        sql.run("UPDATE {email} SET userpass=''")
        warn("The stored mail passwords of this old version cannot be read. Enter them again under E-mails.")


@task("d51f303a")
def html_templates(warn):
    with seed.loaded("email_template_group", "email_template") as rows:
        for group, new_id in add_seed_rows("email_template_group", rows("email_template_group"), drop=("tpl_id",),
                                           created=now(), updated=now()):
            add_seed_rows("email_template", rows("email_template", f"tpl_id={int(group['tpl_id'])}"), tpl_id=new_id,
                          created=now(), updated=now())


def _old_field(flags: int) -> dict:
    """The three columns that `flags` replaced in 1.9.6, so that patch arrives at the same flags again."""
    agent, client = flags & 0x1000, flags & 0x100
    required = {0x4400: 1, 0x400: 2, 0x4000: 3}.get(flags & 0x4400, 0)
    bits = ((0x20, 1), (0x40000, 2), (0x10000, 4), (0x20000, 8), (0x10, 16), (0x40, 32))
    return {"private": (0 if client else 1) if agent else 2, "required": required,
            "edit_mask": sum(bit for flag, bit in bits if flags & flag)}


def _add_form(rows, form: dict) -> None:
    form_id = sql.insert("form", {k: v for k, v in form.items() if k != "id"} | {"created": now(), "updated": now()})
    for field in rows("form_field", f"form_id={int(form['id'])}"):
        # a fresh install's field numbers (PHP's form.yaml set them), where still free
        free = not sql.value("SELECT COUNT(*) FROM {form_field} WHERE id=%s", [field["id"]])
        data = {k: v for k, v in field.items() if k != "id" or free} | _old_field(field["flags"] or 0)
        sql.insert("form_field", data | {"form_id": form_id, "created": now(), "updated": now()})


@task("dad45ca2")
def forms(warn):
    with seed.loaded("form", "form_field") as rows:
        for form in sorted(rows("form", "type IN ('U','T','C','O')"), key=lambda f: "UTCO".index(f["type"])):
            if not sql.value("SELECT COUNT(*) FROM {form} WHERE type=%s", [form["type"]]):
                _add_form(rows, form)


@task("61c9d5d7")
def company_name(warn):
    field = sql.rows("SELECT f.id AS field_id, f.form_id FROM {form_field} f JOIN {form} m ON m.id=f.form_id "
                     "WHERE m.type='C' AND f.name='name'")
    if not field:
        return
    title = sql.value("SELECT value FROM {config} WHERE `key`='helpdesk_title'")
    entry = sql.value("SELECT id FROM {form_entry} WHERE form_id=%s AND object_type='C'", [field[0]["form_id"]])
    if not entry:
        entry = sql.insert("form_entry", {"form_id": field[0]["form_id"], "object_type": "C", "sort": 1,
                                          "created": now(), "updated": now()})
    for other in sql.rows("SELECT id, name FROM {form_field} WHERE form_id=%s", [field[0]["form_id"]]):
        sql.run("INSERT IGNORE INTO {form_entry_values} (entry_id, field_id, value) VALUES (%s, %s, %s)",
                [entry, other["id"], title if other["name"] == "name" else None])


@task("934954de")
def core_files(warn):
    with seed.loaded("file", "file_chunk") as rows:
        for file in rows("file"):
            if sql.value("SELECT COUNT(*) FROM {file} WHERE name=%s AND size=%s", [file["name"], file["size"]]):
                continue
            file_id = sql.insert("file", {k: v for k, v in file.items() if k != "id"} | {"created": now()})
            add_seed_rows("file_chunk", rows("file_chunk", f"file_id={int(file['id'])}"), drop=(), file_id=file_id)
            sql.insert("attachment", {"object_id": 0, "type": "D", "inline": 1, "file_id": file_id})


@task("f1ccd3bb")
def drop_mail_info_key(warn):
    if sql.exists("ticket_email_info") and any(r["Column_name"] == "thread_id" and r["Key_name"] == "PRIMARY"
                                               for r in sql.rows("SHOW INDEX FROM {ticket_email_info}")):
        sql.run("ALTER TABLE {ticket_email_info} DROP PRIMARY KEY")


def _add_pages(*types: str) -> None:
    with seed.loaded("content") as rows:
        for page in rows("content"):
            if page["type"] not in types or sql.value("SELECT COUNT(*) FROM {content} WHERE type=%s", [page["type"]]):
                continue
            sql.insert("content", {k: v for k, v in page.items() if k != "id"}
                       | {"lang": "en_US", "isactive": 1, "created": now(), "updated": now()})


@task("f5692e24")
def system_pages(warn):
    _add_pages("registration-staff", "pwreset-staff", "banner-staff", "registration-client", "pwreset-client",
               "banner-client", "registration-confirm", "registration-thanks", "access-link")


@task("8f99b8bf")
def sequences(warn):
    with seed.loaded("sequence") as rows:
        add_seed_rows("sequence", rows("sequence"), drop=(), updated=now())
    highest = sql.value("SELECT MAX(ticket_id) FROM {ticket}") or 0
    sql.run("UPDATE {sequence} SET `next`=%s WHERE id=1", [highest + 1])


# --- 1.9 and later --------------------------------------------------------------------------------------------------------

@task("9143a511")
def ticket_statuses(warn):
    if sql.value("SELECT COUNT(*) FROM {list} WHERE type='ticket-status'"):
        return
    with seed.loaded("list", "ticket_status", "form", "form_field") as rows:
        for found in rows("list", "type='ticket-status'"):
            list_id = sql.insert("list", {k: v for k, v in found.items() if k != "id"} | {"created": now(), "updated": now()})
            # the form of a status's own properties belongs to the list by its number
            for form in rows("form", f"type='L{int(found['id'])}'"):
                _add_form(rows, form | {"type": f"L{list_id}"})
        add_seed_rows("ticket_status", rows("ticket_status"), drop=(), created=now(), updated=now())


@task("0d6099a6")
def agent_permissions(warn):
    base = ["user.create", "user.edit", "user.delete", "user.manage", "user.dir", "org.create", "org.edit", "org.delete"]
    for agent in sql.rows("SELECT s.staff_id, r.permissions FROM {staff} s LEFT JOIN {role} r ON r.id=s.role_id"):
        own = perms(agent["permissions"])
        granted = dict.fromkeys(base + [p for p in ("faq.manage", "emails.banlist") if p in own], 1)
        sql.run("UPDATE {staff} SET permissions=%s WHERE staff_id=%s", [_json(granted), agent["staff_id"]])
    # names broken by 1.9.9
    sql.run("UPDATE {user} SET name=LTRIM(REPLACE(name, ' <div>', '')) WHERE name LIKE ' <div>%%'", [])


@task("5cd0a25a")
def instructions_as_html(warn):
    for name, column in (("form", "instructions"), ("form_field", "hint")):
        for row in sql.rows(f"SELECT id, `{column}` AS text FROM {{{name}}} WHERE `{column}` <> ''"):  # nosec B608
            sql.run(f"UPDATE {{{name}}} SET `{column}`=%s WHERE id=%s", [html.escape(row["text"]), row["id"]])  # nosec B608


@task("36f6b328")
def tasks_setup(warn):
    with seed.loaded("form", "form_field", "sequence") as rows:
        for form in rows("form", "type='A'"):
            if not sql.value("SELECT COUNT(*) FROM {form} WHERE type='A'"):
                _add_form(rows, form)
        for found in rows("sequence", "id=2"):
            new_id = sql.insert("sequence", {k: v for k, v in found.items() if k != "id"} | {"updated": now()})
            put_setting("task_number_format", "###")
            put_setting("task_sequence_id", new_id)
    for role in sql.rows("SELECT id, permissions FROM {role}"):
        own = perms(role["permissions"])
        for action in ("create", "edit", "reply", "delete", "close", "assign", "transfer"):
            if f"ticket.{action}" in own:
                own[f"task.{action}"] = 1
        sql.run("UPDATE {role} SET permissions=%s WHERE id=%s", [_json(own), role["id"]])


@task("1ee831c8")
def roles_from_groups(warn):
    ticket = {"create": "can_create_tickets", "edit": "can_edit_tickets", "reply": "can_post_ticket_reply",
              "delete": "can_delete_tickets", "close": "can_close_tickets", "assign": "can_assign_tickets",
              "transfer": "can_transfer_tickets"}
    wanted = {f"{kind}.{action}": column for kind in ("ticket", "task") for action, column in ticket.items()}
    wanted |= {"emails.banlist": "can_ban_emails", "canned.manage": "can_manage_premade", "faq.manage": "can_manage_faq",
               "stats.agents": "can_view_staff_stats"}
    for group in sql.rows("SELECT * FROM {group}" if sql.exists("group") else "SELECT * FROM {groups}"):
        group_id = group.get("id", group.get("group_id"))
        name = group.get("name", group.get("group_name"))
        granted = {perm: 1 for perm, column in wanted.items() if group.get(column)}
        role = sql.insert("role", {"flags": 1, "name": f"{name} Role", "notes": name, "permissions": _json(granted),
                                   "created": now(), "updated": now()})
        table = "{group}" if sql.exists("group") else "{groups}"
        key = "id" if "id" in group else "group_id"
        sql.run(f"UPDATE {table} SET role_id=%s WHERE {key}=%s", [role, group_id])  # nosec B608
        sql.run("UPDATE {staff} SET role_id=%s WHERE group_id=%s", [role, group_id])


DATE_LETTERS = {"d": "dd", "D": "EEE", "j": "d", "l": "EEEE", "N": "e", "w": "c", "z": "D", "W": "w", "F": "MMMM", "m": "MM",
                "M": "MMM", "n": "M", "o": "Y", "Y": "y", "y": "yy", "A": "a", "g": "h", "G": "H", "h": "hh", "H": "HH",
                "i": "mm", "s": "ss", "u": "SSSSSS", "e": "VV", "O": "ZZZ", "P": "ZZZZZ", "T": "z",
                "c": "yyyy-MM-dd'T'HH:mm:ssXXXXX", "r": "EEE, d MMM yyyy HH:mm:ss XXXXX"}


@task("b26f29a6")
def date_formats(warn):
    stamp = "SELECT updated FROM {config} WHERE namespace='core' AND `key`=%s"
    installed = sql.value(stamp, ["schema_signature"])
    changed = False
    for key in ("datetime_format", "daydatetime_format", "time_format", "date_format"):
        if (old := setting(key)) is not None:
            put_setting(key, "".join(DATE_LETTERS.get(c, c) for c in old))
            changed = changed or sql.value(stamp, [key]) != installed
    put_setting("date_formats", "custom" if changed else "")


@task("934b8db8")
def queues(warn):
    old = sql.rows("SELECT * FROM {queue}")
    sql.run("TRUNCATE TABLE {queue}")
    names = ("queue_column", "queue", "queue_columns", "queue_sort", "queue_sorts")
    with seed.loaded(*names) as rows:
        for name in names:
            sql.run(f"DELETE FROM {{{name}}}")  # nosec B608
            add_seed_rows(name, rows(name), drop=())
    for row in old:
        config = perms(row.get("config"))
        if not row.get("title") or not config:
            continue
        criteria = []
        for key, checked in config.items():
            field = key.removesuffix("+search")
            if field == key or not checked:
                continue
            method = config.get(f"{field}+method") or ("includes" if f"{field}+includes" in config else "set")
            method = next(iter(method)) if isinstance(method, dict) else method
            criteria.append([field, method, config.get(f"{field}+{method}")])
        if config.get(":keywords"):
            criteria.append([":keywords", None, config[":keywords"]])
        sql.insert("queue", {k: row.get(k) for k in ("staff_id", "title", "created", "updated")} | {
            "root": "T", "flags": 16, "parent_id": 0, "config": _json({"criteria": criteria, "conditions": []})})
    put_setting("default_ticket_queue", 1)


@task("26fd79dc")
def event_numbers(warn):
    sql.run("UPDATE {thread_event} t INNER JOIN {event} e ON e.name=t.state SET t.event_id=e.id WHERE t.event_id IS NULL")


@task("00c949a6")
def schedules(warn):
    if sql.value("SELECT COUNT(*) FROM {schedule}"):
        return
    with seed.loaded("schedule", "schedule_entry", "config") as rows:
        for name in ("schedule", "schedule_entry"):
            add_seed_rows(name, rows(name), drop=(), created=now(), updated=now())
        for row in rows("config", "namespace LIKE 'schedule.%'"):
            put_setting(row["key"], row["value"], row["namespace"])


@task("87d4a323")
def merge_information(warn):
    if "extra" in sql.columns("thread_entry"):
        sql.run("INSERT INTO {thread_entry_merge} (thread_entry_id, data) "
                "SELECT id, extra FROM {thread_entry} WHERE extra IS NOT NULL")


@task("4bd47d94")
def mail_references(warn):
    sql.run("INSERT INTO {thread_entry_email_new} SELECT id, thread_entry_id, NULL, mid, headers FROM {thread_entry_email}")


@task("e7038ce9")
def indexes_and_defaults(warn):
    for spec in ("department:flags", "draft:staff_id", "draft:namespace", "file:type", "file:created", "file:size",
                 "form:type", "form_field:form_id", "form_field:sort", "queue:staff_id", "queue:parent_id",
                 "staff:isactive", "staff:onvacation", "task:flags", "ticket:ticket_pid", "team_member:staff_id",
                 "user:default_email_id", "user:name"):
        name, column = spec.split(":")
        if not any(r["Column_name"] == column and r["Key_name"] != "PRIMARY" for r in sql.rows(f"SHOW INDEX FROM {{{name}}}")):
            sql.run(f"CREATE INDEX `{column}` ON {{{name}}} (`{column}`)")
    for agent in sql.rows("SELECT staff_id, permissions FROM {staff}"):
        granted = perms(agent["permissions"]) | {"visibility.departments": 1, "visibility.agents": 1}
        sql.run("UPDATE {staff} SET permissions=%s WHERE staff_id=%s", [_json(granted), agent["staff_id"]])
    _add_pages("email2fa-staff")
    for event in ("login", "logout", "message", "note"):
        if not sql.value("SELECT COUNT(*) FROM {event} WHERE name=%s", [event]):
            sql.insert("event", {"name": event})


@task("c37e1656")
def plugin_instances(warn):
    for plugin in sql.rows("SELECT id, name, isactive FROM {plugin}"):
        namespace = f"plugin.{plugin['id']}"
        found = {r["key"]: r["value"] for r in sql.rows("SELECT `key`, value FROM {config} WHERE namespace=%s", [namespace])}
        sql.insert("plugin_instance", {"plugin_id": plugin["id"], "name": plugin["name"], "flags": 1 if plugin["isactive"] else 0,
                                       "config": _json(found), "created": now(), "updated": now()})
        sql.run("DELETE FROM {config} WHERE namespace=%s", [namespace])


@task("e2b4e5cb")
def mail_accounts(warn):
    for row in sql.rows("SELECT * FROM {email}"):
        shared = {"email_id": row["email_id"], "auth_bk": "basic", "created": now(), "updated": now()}
        if row.get("mail_host"):
            after = "delete" if row["mail_delete"] else "archive" if row["mail_archivefolder"] else "nothing"
            sql.insert("email_account", shared | {
                "type": "mailbox", "active": row["mail_active"], "host": row["mail_host"], "port": row["mail_port"],
                "protocol": row["mail_protocol"], "folder": row.get("mail_folder"), "fetchfreq": row["mail_fetchfreq"],
                "fetchmax": row["mail_fetchmax"], "archivefolder": row["mail_archivefolder"], "postfetch": after,
                "last_error": row["mail_lasterror"], "last_activity": row["mail_lastfetch"],
                "num_errors": row["mail_errors"], "username": row["userid"], "passwd": row["userpass"]})
        if row.get("smtp_host"):
            account = shared | {"type": "smtp", "protocol": "SMTP", "active": row["smtp_active"], "host": row["smtp_host"],
                                "port": row["smtp_port"], "allow_spoofing": row["smtp_spoofing"]}
            if not row["smtp_auth"]:
                account["auth_bk"] = "none"
            elif not row.get("smtp_auth_creds"):
                account["auth_bk"] = "mailbox"
            else:
                account |= {"username": row.get("smtp_userid"), "passwd": row.get("smtp_userpass")}
            sql.insert("email_account", account)


@task("f0d2e14d")
def central_config(warn):
    for row in sql.rows("SELECT id, plugin_id, config FROM {plugin_instance} WHERE config IS NOT NULL"):
        for key, value in perms(row["config"]).items():
            put_setting(key, json.dumps(value) if isinstance(value, dict | list) else value,
                        f"plugin.{row['plugin_id']}.instance.{row['id']}")
    unread = 0
    for row in sql.rows("SELECT id, email_id, username, passwd FROM {email_account} WHERE username IS NOT NULL"):
        namespace = f"email.{row['email_id']}.account.{row['id']}"
        put_setting("username", row["username"], namespace)
        if not row["passwd"]:
            continue
        plain = decrypt(row["passwd"], row["username"], secret_salt())
        if plain is None:
            unread += 1
            continue
        subkey = hashlib.md5((row["username"] + namespace).encode(), usedforsecurity=False).hexdigest()
        put_setting("passwd", encrypt(plain, subkey), namespace)
    if unread:
        warn(f"{unread} mail passwords could not be opened (is OST_SECRET_SALT the old site's?). Enter them again.")


def finish(warn) -> None:
    """What PHP built after the last patch: the search copies of the built-in forms (__cdata)."""
    # 1.6 kept passwords as MD5, which is refused here (api/passwords.py)
    if unable := sql.value("SELECT COUNT(*) FROM {staff} WHERE passwd NOT LIKE '$%%'", []):
        warn(f"{unable} agents have a password too old to sign in with. Set one with: "
             "python manage.py set_password USERNAME (the others can then be reset under Agents).")
    kinds = (("ticket", "ticket_id", "T", ("subject", "priority")), ("user", "user_id", "U", None),
             ("organization", "org_id", "O", None), ("task", "task_id", "A", ("title",)))
    with seed.loaded("form", "form_field") as rows:
        for form in rows("form", "type IN ('U','T','C','O','A')"):
            if not sql.value("SELECT COUNT(*) FROM {form} WHERE type=%s", [form["type"]]):
                _add_form(rows, form)
    for name, key, kind, wanted in kinds:
        fields = sql.rows("SELECT f.id, f.name, f.type FROM {form_field} f JOIN {form} m ON m.id=f.form_id "
                          "WHERE m.type=%s AND f.name <> ''", [kind])
        if wanted:
            fields = [f for f in fields if f["name"] in wanted]
        fields = [f for f in fields if f["name"].isidentifier() and f["type"] not in ("break", "info")]
        if not fields:
            continue
        sql.run(f"DROP TABLE IF EXISTS {{{name}__cdata}}")
        made = "".join(f", `{f['name']}` mediumtext" for f in fields)
        sql.run(f"CREATE TABLE {{{name}__cdata}} (`{key}` int unsigned NOT NULL PRIMARY KEY{made})")
        # a choice is stored with the chosen number beside it: the copy of a priority holds the number
        chosen = ", ".join(
            f"MAX(IF(v.field_id={int(f['id'])}, {'v.value_id' if f['type'] == 'priority' else 'v.value'}, NULL))" for f in fields)
        sql.run(f"INSERT IGNORE INTO {{{name}__cdata}} SELECT t.object_id, {chosen} FROM {{form_entry}} t "  # nosec B608
                "JOIN {form_entry_values} v ON v.entry_id=t.id WHERE t.object_type=%s GROUP BY t.object_id", [kind])
