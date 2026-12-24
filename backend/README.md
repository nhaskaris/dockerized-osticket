# osTicket backend (Django)

The new backend that will replace the PHP code behind the React screens, one area at a time. It reads and
writes the same MySQL 8.4 database osTicket uses. This folder is only the skeleton so far: health checks,
secure settings, tests and a hardened container. Nothing of the running site depends on it.

## Run it next to the site

Add to `.env`:

```
BACKEND_SECRET_KEY=<a long random string>     # python3 -c "import secrets;print(secrets.token_urlsafe(64))"
```

It connects to the database with the same user as PHP (`MYSQL_USER` / `MYSQL_PASSWORD`), so an existing installation
needs nothing else. The one table osTicket's setup does not make, `ost_audit`, is created when the container starts.

```bash
docker compose -f docker-compose.yml -f docker-compose.backend.yml up -d --build backend
curl http://127.0.0.1:8000/healthz     # {"status": "ok"}
curl http://127.0.0.1:8000/readyz      # {"status": "ok"} when the database answers
```

## Running without PHP

`docker-compose.django.yml` is the whole site without PHP: the database, this backend, the four background workers
(mail fetching, webhooks, overdue tickets, clean-up jobs with the update check) and a small nginx that serves the built
screens and static files. It uses the same database and volumes as `docker-compose.yml`, so it takes its place:

```bash
docker compose -f docker-compose.django.yml up -d --build --remove-orphans
```

`.env` needs what the PHP site had, plus:

- `BACKEND_SECRET_KEY` (see above);
- `OST_SECRET_SALT` only when there is no `ost-config.php` from a PHP install in the config volume;
- `BACKEND_ALLOWED_HOSTS`: the names the site is opened with (default `localhost,127.0.0.1`).

The sign-in cookies are marked Secure: open the site over **HTTPS** (TLS ended in front of the web container, with
`BACKEND_FORWARDED_PROTO=https` and `BACKEND_PROXY_HOPS=2`), or on `localhost` for a try. An existing database may
need `manage.py upgrade` first (below). A new, empty one is installed at start-up (next section).

To switch a site that already runs in Docker, `./update.sh` does the backup, the settings, the database upgrade and the
start (top-level README, "Updating with `update.sh`"). `python manage.py plugin <folder>` installs one of the plugins in
`backend/plugins/` from the command line.

## A first install, without PHP

`python manage.py install` sets up an empty database: the tables and starting data of a fresh osTicket, then the name,
addresses and first administrator from the `OST_*` variables of `.env`. A database that already has osTicket is never
touched. `docker-compose.django.yml` runs it at start-up (`BACKEND_AUTO_INSTALL=0` turns that off). It needs:

- `OST_USERNAME` (not `admin`) and `OST_PASSWD` (12 characters or more);
- `OST_SECRET_SALT`, a long random text that must never change: stored mail passwords are locked with it;
- `OST_HELPDESK_URL`, `OST_EMAIL`, `OST_ADMIN_EMAIL`, `OST_NAME`, `OST_TIMEZONE` as wanted.

Beside the PHP web container (`docker-compose.backend.yml`) it is off: PHP's installer does the same job on an empty
database.

`api/install/seed.sql` is what gets loaded. It is a dump of PHP's own installer, not written by hand; after a schema change
make it again with `dev/seed.sh <web image>`.

## Upgrading an older osTicket (1.6 on)

Point the backend at the old database (`OST_TABLE_PREFIX` as the old site's, `OST_SECRET_SALT` the value of
`SECRET_SALT` in its `ost-config.php`), **back the database up**, then:

```sh
docker compose -f docker-compose.yml -f docker-compose.backend.yml exec backend python manage.py upgrade        # says what it would do
docker compose -f docker-compose.yml -f docker-compose.backend.yml exec backend python manage.py upgrade --yes
```

The steps cannot be undone: after a failure restore the backup, fix the cause and run it again. Read what it prints at
the end. From 1.6 and 1.7:

- attachments kept as files are read from the old upload folder; mount it and name it in `OST_UPGRADE_ATTACHMENTS`;
- stored mail passwords cannot be read and are cleared;
- 1.6 agent passwords are refused: `python manage.py set_password USERNAME`.

Old PHP plugins do not run here (see Plugins). The patches and data steps are PHP's upgrader rewritten
(`api/upgrade/`); they were compared with its result on installs of 1.6, 1.7.0, 1.8.0, 1.10 and 1.14.

## Models of the existing tables

`osticket/` holds Django models for every table of an osTicket 1.18.5 install with this fork's additions
(79 tables, one module per area: `people`, `tickets`, `forms`, `tasks`, `knowledge`, `mail`, `queues`, `system`,
`issues`), so the backend reads and writes the same database as the PHP site.

- Every model is `managed = False`: Django never creates or alters these tables, the PHP site owns the schema.
  A test fails if a migration appears for them.
- Table names are written without the prefix; `OST_TABLE_PREFIX` (default `ost_`) adds it, so a site migrated with
  another prefix works.
- osTicket has no database foreign keys and stores "no related row" as `0`. `LegacyForeignKey` hides that:
  `ticket.staff` is `None` for an unassigned ticket, and setting it to `None` writes `0` again. Filter the
  unassigned with `staff_id=0`, not `staff__isnull=True`.
- `tests/fixtures/osticket-schema.sql` is a `mysqldump --no-data` of an installed osTicket; `tests/test_osticket_schema.py`
  checks every model column against it (name, kind, length, NULL, primary key) without a database.
  Regenerate it from a real install when the PHP schema changes.
- Rows can point at nothing (`0`) or at a deleted row, because there are no foreign keys. Every relation is a
  `LegacyForeignKey`, which joins with LEFT JOIN, so `select_related` never drops such rows. Only members of a
  composite primary key (Django forbids `null` there) are plain relations.
- Dates are read as UTC (`USE_TZ`). On the test install the database and PHP both run in UTC; a site whose
  database time zone differs would need `TIME_ZONE` set to it. Not yet checked on a real migrated site.

## The first routes (`api/`)

Built so far, following `docs/rest-api.md` (errors are `application/problem+json`):

| Route | What it does |
| --- | --- |
| `GET /api/v1/auth/config` | public; gives the CSRF token (also set as the `csrftoken` cookie) and `signed_in` |
| `POST /api/v1/auth/sessions` | sign in with `{"username", "password"}` (the user name or the email); 201 + the agent |
| `DELETE /api/v1/auth/sessions/current` | sign out |
| `GET /api/v1/me` | who is signed in, their departments |
| `PUT /api/v1/me/password` | the agent chooses a new password: `{"current_password", "new_password"}`; 204 |
| `GET /api/v1/tickets` | the tickets the agent may see; `?status=open\|closed\|any`, `assignee=me\|<id>`, `q=`, `ordering=-created`, `page`, `page_size` (at most 100) |
| `GET /api/v1/tickets/{id}` | one ticket with its conversation; a ticket the agent may not see is a 404 |

- **Passwords** are checked against the hashes osTicket already stores (bcrypt, `$2a$`/`$2y$`), so agents keep
  their passwords, and **upgraded to Argon2id** (Django's hasher, the OWASP first choice) the first time the agent
  signs in here: the hash is replaced only if it is still the one that was checked, and if the database refuses
  the write the sign-in still works and the old hash stays. A new password (`PUT /me/password`) is always Argon2id,
  checked with Django's validators (12 characters at least, not a common or all-numeric one, not like the user
  name), and ends the agent's other sessions. Argon2 hashes with settings weaker than today's are renewed the same
  way. Nothing else is written (no `lastlogin`). Other formats (old MD5, phpass portable) are refused. Agents with two-factor, an external sign-in (LDAP, SSO) or a forced password change get a
  `403 sign-in-not-supported` and keep using the classic panel for now.
- **Session**: a signed cookie (`ost_api_session`, HttpOnly, Secure, SameSite=Lax) that holds only the agent id, the
  sign-in time and a fingerprint of the password hash. Every request reads the agent again, so a changed password or a
  locked account ends the session at once; it lasts 8 hours idle and 24 hours at most. There is no session table;
  the price is that a copy of a cookie taken before sign-out stays valid
  until then (a server-side session table can replace this later without changing the routes).
- **Argon2 and the PHP panel** (matters while both run, and for a rollback to the PHP site): the hash is stored as the standard `$argon2id$v=19$...` string (not with Django's
  own `argon2` prefix), and `osTicket/upload/include/class.passwd.php` reads it with PHP's `password_verify()`, so an
  agent whose hash was upgraded still signs in on the classic panel; a password changed there is written as bcrypt
  again and upgraded at the next sign-in here. The switch is `OST_ARGON2_PASSWORDS` (compose: `BACKEND_ARGON2_PASSWORDS`,
  on there; off in the code). **Going back to an older web image after agents signed in here locks those agents out
  of the PHP panel** (their hash is Argon2 and that PHP cannot read it); then set a new password on them in the
  database or keep the new image. Hashing needs about 100 MiB of memory per sign-in.
- **CSRF**: unsafe requests (and the sign-in) need the `X-CSRFToken` header with the token from `auth/config`.
- **Failed sign-ins** are counted in osTicket's `config` table (namespace `security.login.api.staff.*`), with the
  limits from Admin Panel > Settings > Access, shared by all workers. If that table cannot be written the sign-in
  is refused (see Database rights).
- **Who sees which ticket** follows `Staff::getTicketsVisibility()` of the PHP code: assigned to the agent or their
  team (open or closed), or in one of their departments (primary, extra, managed, and sub-departments), unless the
  agent is limited to assigned tickets. Tickets referred to the agent, to one of their teams, or (unless limited) to one
  of their departments are visible too, also when the referral sits on the child conversation of a merged ticket.
- **Not done yet in these routes**: attachments and events in the conversation, custom form fields, queues and
  saved searches, the `can` object, sanitising the HTML of a message (it is returned as stored).

### Background jobs (the cron.php of the PHP site)

osTicket's `cron.php` does ten things. Here they are management commands, run as their own containers (compose profile
`workers`, one loop each, same image, no port, the same read-only hardening):

| PHP job | Here | Container |
|---|---|---|
| mail fetcher | `manage.py fetch_mail --loop 60` | `osticket-mail` (`BACKEND_MAIL_SECONDS`) |
| webhook retries (cron signal) | `manage.py process_webhooks --loop 60` | `osticket-webhooks` |
| ticket monitor: overdue | `manage.py check_overdue --loop 300` | `osticket-overdue` |
| ticket monitor: expired locks, purge drafts, purge old system logs, clean password-reset tokens, orphaned files | `manage.py housekeeping --loop` (`api/housekeeping.py`; each job at its own pace: locks and tokens 5 min, drafts and files hourly, logs daily; `housekeeping drafts files` runs just those once) | `osticket-housekeeping` |

Start them with `BACKEND_DISABLE_PHP_CRON=1 docker compose -f docker-compose.yml -f docker-compose.backend.yml --profile workers up -d --build`.
**The PHP cron must be off while they run** (`BACKEND_DISABLE_PHP_CRON=1` sets `OST_DISABLE_CRON=1` on the web container):
two fetchers on one mailbox can open a ticket twice. Without the profile nothing changes: the PHP cron keeps doing everything.

- Purges: system log entries older than *Log retention* (months, 0 = keep) from the settings; drafts not touched for 14 days
  with their attachment rows; password-reset tokens older than the reset window; ticket files nothing refers to after a day,
  only those stored in the database (a file in another storage backend is left and counted in the log, because deleting
  its row would leave the bytes behind).
- **Not ported, on purpose**: PHP session clean-up (sessions here are signed cookies, nothing is stored); `OPTIMIZE TABLE`
  (InnoDB does not need it); the plugin signals of the cron job: service health checks (issues
  area), update check (admin area), search indexing (PHP search), and the creation of missing custom-form data tables
  (`ensureCdataTables`, not ported). The first two come with the issues and admin areas.

### Second factor, forgotten password, translations (`api/twofa.py`, `signin.py`, `translations.py`)

- **Two-factor** (agents of both osTicket backends: *Email* `2fa-email`, and *Authenticator* `auth.agent` of the auth-2fa
  plugin, read from the `staff.<id>` rows of `config`). `POST /auth/sessions` with the right password answers
  **202** `{status: "two-factor-required", method: "email"|"authenticator", expires_in: 360, csrf_token}` and the session
  holds only a *pending* step (no route works yet; the CSRF token changes, use the one in the answer). For e-mail 2FA the six-digit
  code is mailed from the alert address with the `email2fa-staff` template. `POST /auth/sessions/two-factor {token}` finishes
  the sign-in (**201** + the agent, like the password sign-in). The code is good for 6 minutes and the attempt ends after 3 wrong
  codes (401 `two-factor-expired`: sign in again). Wrong codes are also counted in the `config` table with the sign-in
  failures (the cookie is readable and replayable, so it cannot be the only counter); the count is cleared only when the
  second factor is passed. A mailed code is kept in the cookie only as a keyed hash. The TOTP is RFC 6238 (SHA-1, 6 digits,
  30 s, one step either side), no extra package.
  Still `403 sign-in-not-supported`: a 2FA method that is not set up, an unknown one, and *Require 2FA for agents* with no method
  chosen (set it up on the classic panel first). Setting 2FA up and resetting it are not ported.
- **Forgotten password**: `POST /auth/password-resets {username}` (username or e-mail) always answers **202**, whether or not the
  account exists, takes about 1.4-1.65 s like the PHP, writes a `pwreset` row (the 48-character token, the agent's id) and mails the
  `pwreset-staff` template (`%{reset_link}` is `<helpdesk url>/scp/pwreset.php?token=...`, the PHP page that forwards to the React
  reset screen), and puts a warning in the system log. Nothing is sent for unknown, inactive, password-less or LDAP/SSO agents.
  Counted per account and address (too many requests: 429). `PUT /auth/password-resets/{token} {username, new_password}` checks the
  token (right agent, newer than *Password reset window*), applies the password rules, stores the new hash, deletes every reset
  token of the agent and answers 204; then the agent signs in (so a second factor still applies). **Not the same as the PHP**,
  which signed the agent in at once and then forced a password change. Disabled by *Allow password resets* off (403). Wrong tokens
  are throttled (400, then 429).
- **`GET /translations`** (signed in or not): `{language, strings}`: the English text -> translation of the user's language:
  `?lang=`, else the saved language of the agent or customer, else `Accept-Language`, else the help desk's system language; only
  the system and secondary languages count. The texts come from the `.po` files (see Languages below); untranslated ones are left
  out and English needs none. `OST_STRINGS_FILE` can point at the build's `strings.json` to send only the texts the React code
  uses; without it all texts of the language are sent.

### Images folder (Asset Manager)

The `osticket_images` volume (see `docker-compose.yml`) is also mounted as the backend's `/assets` (`OST_ASSETS_DIR`). At every
start the web container lets group 10001 (the backend) write there. When updating from a version without the volume, copy
the uploaded images out first (see the main README).

### Ticket actions (`api/actions.py`, `api/ticket_views.py`)

- `PATCH /tickets/{id}` with `status` (a status id), `assignee` (`{"staff": id}`, `{"team": id}` or `null`) and
  `is_answered`; `POST /tickets/bulk` (`ids`, then `status` or `assignee`; every ticket is checked on its own and the
  answer lists the ones that failed); `POST /tickets/{id}/entries` (`type` `response` or `note`, `body`, `title`,
  optional `status`); `GET /tickets/{id}/options` and `/reply-options`. A ticket's `can` object says what the agent
  may do, from the roles (`api/permissions.py`: primary role, per-department roles, the primary role on assigned tickets).
- They write what the PHP writes: the thread entry, `thread.lastresponse`, the ticket columns (`isanswered`, `closed`,
  `reopened`, `lastupdate`, assignee/team, the closing agent), the timeline rows (`thread_event`, with the earlier
  `closed` event struck out on reopen), the referral to the previous assignee on close, and the draft clean-up.
- **More routes** (each writes what the PHP writes, and logs the same `thread_event` rows):
  - `POST /tickets/{id}/transfer` (`department`, `comments`, `refer`), `DELETE /tickets/{id}`, `PUT /tickets/{id}/requester`,
    `GET|POST /tickets/{id}/collaborators`, `DELETE /tickets/{id}/collaborators/{user}`, `PATCH` with `is_overdue: true`
    (department manager only).
  - `POST /tickets/{id}/merge` (`mode` `combine|separate|link`, `tickets` = numbers, `participants`, `close_children_status`)
    and `DELETE /tickets/{id}/merge` (unlink). Existing groups can be re-organised as in the classic panel: more tickets
    added to a parent, a linked ticket moved to another parent, a link group turned into a merge (children carried over),
    and a merged group switched between combine and separate (send `tickets: []`). A merged child cannot be moved, a
    merged group cannot become links, and a child cannot lead a group (422).
  - `GET /tickets/{id}/relations`: collaborators, the merge/link `family` (parent, children, type), `tasks` of the ticket,
    the `banned` flag and what the agent may do (`can`: edit, merge, link, ban, overdue, task).
  - `GET /tickets/{id}/fields` and `PATCH /tickets/{id}/fields/{key}` (`topic`, `sla`, `source`, `duedate` or a form-field id;
    text, memo, yes/no, choices, date and the priority). File and list fields are listed as not editable.
  - `GET /tickets/{id}/canned-responses/{id}` (the text with `%{ticket.*}`, `%{staff.*}` ... filled in).
  - `POST /tickets` (agent opens a ticket: `user` or `name`+`email`, `topic`, `subject`, `text` or `html`, `priority`,
    `department`, `assignee`, `duedate`, `fields`, `note`, `attachments`), `GET /tickets/create-options`,
    `GET /help-topics/{id}/form`. A new requester needs the `user.create` permission.
  - `POST /uploads` (multipart `file`, up to 20) returns a token per file; the token goes into `attachments` of an entry or a
    new ticket. Files are stored like osTicket stores them (`file` + `file_chunk`, backend `D`), checked against
    *Maximum file size* and *Allowed file types*; `GET /tickets/{id}/attachments/{id}` downloads (always as an attachment,
    `nosniff`, sandboxed). Attachments are added to the reply e-mail.
  - **Rich text**: `format: "html"` on an entry or `html` on a new ticket; the HTML is cleaned with an allowlist
    (`api/richtext.py`, nh3/Ammonia: no scripts, event handlers, `javascript:` links or style properties that load
    resources). Plain `text` stays the default.
  - **Ticket lock** (`api/locks.py`): taken while replying or noting (mode "on activity") and when the ticket is opened (mode
    "on view"), released after the post; the ticket answer carries `lock`; another agent's live lock gives 409.
  - **Ban list** (`api/banlist.py`): `PUT|DELETE /tickets/{id}/ban` adds or removes the requester's address as an
    "email equals" rule of the filter SYSTEM BAN LIST (created if missing); needs the `emails.banlist` permission.
    The ticket answer has `banned`, and a reply to a banned address is refused (422), as in the PHP.
  - **SLA due dates** (`api/sla.py`): `est_duedate` is worked out as `Ticket::getSLADueDate()` does, counting the grace
    period in working hours of the department's schedule, else the plan's, else the help desk's default schedule
    (entries that repeat daily, on weekdays, weekly, monthly or yearly, minus the holiday calendars; schedule time zone).
    It is recomputed when a ticket is opened, reopened, moved to a department with its own SLA, or its SLA or due date
    is edited (which also clears the overdue flag, as `updateEstDueDate()` does). Checked against the 11 PHP-computed
    dates in the local database. A partly-closed holiday is subtracted exactly where the PHP rounds.
  - **Ticket filters** (`api/filters.py`): when an agent opens a ticket, the system ban list and then every active filter
    with target "Any" or "Web" are applied in execution order (rules: equal, not equal, contains, does not contain, starts
    with, ends with, regex; "match all" or "any"; "stop on match"). Actions: reject (403), department, help topic,
    priority, SLA plan, status, agent, team, premade reply (posted as "SYSTEM (Canned Reply)", ticket stays unanswered),
    no auto-response. What a filter changed is logged as an `edited` event ("Ticket Filter"). The rules see the name,
    e-mail, subject, message and `field.<id>` values. Regex patterns are admin-written; the text they run against is cut
    at 100,000 characters.
  - **Organisations** (new tickets): a requester who is new gets the organisation mapped to their e-mail domain
    (`example.org`, or `.example.org` for sub-domains); the organisation may add all members or the primary contacts as
    collaborators (a `collab` event with the organisation) and its account manager may be assigned (after a filter's and
    the help topic's choice). The help topic's default agent/team is also applied now.
  - **`response` on a new ticket** (`response`, `response_format`, `notify`, `signature`): posted as the first reply when
    the agent may reply; with `notify` it is mailed and the answer has `mail.sent`.
  - **Assignment comment**: `comments` on `PATCH /tickets/{id}` with an assignee, and `note` on a new ticket with an
    `assignee`, are posted as a note titled "Ticket claimed by ..." or "Ticket Assigned to ..." (HTML, as the PHP does).
  - **New-ticket notice**: with `notify` and the setting *Notify on new staff ticket* on, the requester gets the
    `ticket.notice` template (the message and any first reply, attachments per *Email attachments*); with the setting
    off, only the first reply is mailed, as an ordinary reply.
  - **Recipients of a reply** are stored on the entry (`thread_entry.recipients`: `{"to": {user id: "Name <addr>"}, "cc":
    {collaborator id: ...}}`, flags "reply all" or "reply to user"), as the PHP does.
  - **Required on close**: fields marked so (and not switched off for the ticket by its help topic) must have a value
    before a ticket can be closed; the ticket answer has `close_blocker` (the reason, or null).
  - **Staff alerts** (`api/mail/alerts.py`), sent from the alert address with the department's `*.alert` templates and the
    recipient rules and *Alerts* settings of the classic panel: new ticket (`ticket.alert`: department members while
    unassigned, manager, account manager, admin), assignment (`assigned.alert`: the agent, or the team's members or lead;
    not for a claim), transfer (`transfer.alert`: assignee or department members, manager) and activity on a new note or
    reply (`note.alert`: last respondent, assignee and team, manager; never the poster). They go out after the change is
    committed and a failure never undoes it.
  - **Webhooks** (`api/webhooks.py`): `ticket.created`, `ticket.closed`, `staff.reply`, `staff.note` with the PHP payload and
    headers; a close that comes with a reply is sent after the reply. Failed deliveries are kept in `webhook_delivery`
    and retried by `python manage.py process_webhooks` (`--loop 60` keeps it running); this takes over from the PHP cron
    and must run in production.
- **Overdue** (`api/overdue.py`, `api/mail/alerts.py`): `python manage.py check_overdue --loop 300` (one pass without
  `--loop`) replaces `Ticket::checkOverdue()` of the PHP cron: open tickets not flagged yet whose own due date, or without
  one the SLA date, has passed get the overdue flag and an `overdue` event, at most 100 per pass. Then the "Stale Ticket
  Alert" (`ticket.overdue` template) goes, from the department's address, to the assignee or the assigned team (the
  department's members when nobody has the ticket) and the manager, following the `Overdue alert` settings of Admin
  Panel > Settings > Alerts; an SLA with "disable overdue alerts" sends none. A manager flagging a ticket by hand
  (`PATCH is_overdue`) sends the same alert. Run it as a second process like `fetch_mail`; it takes over from the PHP cron.
- **Notice to collaborators** (`notices.notify_collaborators`, `collaborator_message_notice`): the `ticket.activity.notice`
  mail to the owner and the other collaborators about a message, as `Ticket::notifyCollaborators()`; the writer is left out
  and the owner is greeted by name unless they were on the original mail. It applies when "Notify collaborators on a new
  message" is on and the message did **not** come by e-mail (the sender's mail program already copied them), so nothing
  calls it yet: the incoming mail path checks the rule and does nothing. It starts to matter with the client portal or an
  API that posts messages.
- **Open tickets limit** (`autoreply.check_open_limit`): when a new ticket brings the requester to exactly the limit, a
  warning is written to the system log (needs `log_level` 2 or more) and mailed to the admin address, and, with "Overlimit
  notice" on and the ticket not opened by an agent or answered with a canned reply, the requester gets the
  `ticket.overlimit` mail and the admin a second "Overlimit Notice". A mail refused for being over the limit is written to
  the system log as "Ticket denied - <address>" (no mail to the admin).

### Tasks (`api/tasks.py`, `api/task_views.py`, `api/mail/task_alerts.py`)

- `GET /tasks?queue=open|assigned|overdue|closed&q=&ordering=` (a search looks in every queue) with `stats` and `can`;
  `GET /tasks/export` is the same list as CSV.
- `POST /tasks` (optional `ticket`, `assignee`, `due`, `attachments`), `GET/PATCH/DELETE /tasks/{id}` (PATCH takes one of
  `status`, `assignee`, `claim`, plus `comments`), `/tasks/{id}/entries`, `/transfer`, `/fields`, `/print`, `POST /tasks/bulk`.
- Permissions are those of the agent's role in the task's department; being assigned lets an agent see and comment on a
  task but gives no permission by itself. Closing and reopening a ticket's task leaves a note on the ticket.
- An agent's e-mail reply to a task alert becomes an internal note on the task.

### My profile (`api/profile.py`)

- `GET /me/profile`: the agent's own settings (name, email, phones, signature, vacation, page size, auto refresh, default
  queue and signature type, paper size, thread order, reply redirect, image attachments, editor spacing, time zone, date
  format, language, locale, the avatar `{url, changeable}`) and `options` for the pickers (the queues the agent may pick
  as default, the enabled languages, paper sizes, time zones). `PATCH /me/profile` changes the fields sent and leaves the
  rest; the result is the new profile. 422 lists what is wrong per field (the same rules as `Staff::updateProfile()`:
  names required, a valid email that is not a system email or another agent's, phones of 7 to 16 digits, "my signature"
  needs a signature). The signature is sanitised like a reply. The password has its own route (`PUT /me/password`), and
  two-factor settings stay on the classic panel for now.
- `PUT /me/avatar` draws a new random avatar (a new code in the `extra` JSON of the staff row, as the PHP does). It
  works only when Admin Panel > Settings > Agent avatar source is the built-in one; with Gravatar it answers 409.
  The picture itself is still served by `avatar.php` of the PHP site (set `OST_ROOT_PATH` if osTicket is not at `/`).
- Phone numbers are stored the way `Format::phone()` does: 7 digits as `555-1234`, 10 as `(555) 123-4567`, anything else as
  typed. The language picker lists `{code, name}` such as `Ελληνικά (Greek, Modern)` or `Português - BR (Portuguese)`; the names
  are osTicket's own `langs.php`, copied to `api/langs.json` (the PHP shows the same without its `intl` extension).

### Half and half: the React screens on this backend

`frontend/src/django.ts` is the client of `/api/v1`. The sign-in screen signs in to PHP as before and then, with the same
password, to Django (a mailed 2FA code is asked again by Django; if it does not match, or the agent signs in through
LDAP/SSO, there is simply no Django session). Every moved call first asks Django and, **without a Django session, uses the
PHP route** as it did; a 401 from Django does the same. `localStorage.setItem('ost.api', 'php')` turns the Django calls off
in one browser. Moved so far (`react: moved` in `legacy/ported.yaml`): translations, queues, counts, advanced-search options,
saved searches, departments, user lookup, dashboard (+ export), agent directory, and My Profile (read, save, password,
avatar; the locale list and the "hide staff name" setting still come from the PHP route).

Not moved yet, because the Django answer is not a drop-in for what the screen draws: the ticket list (the screen shows the
queue's own columns as text cells, which Django does not render yet), the ticket page (its thread has event lines, formatted
dates and avatars that `GET /tickets/{id}` does not give), and everything that returns the ticket page's state (replies,
status/assignee changes, transfer, people, merge, fields, create). Those need the matching Django additions first.

### Two-factor authentication: mandatory, set up and reset (`api/twofa.py`, `twofa_views.py`)

- **Mandatory**: `BACKEND_REQUIRE_2FA` (default `1`) makes it required for every agent; with `0` the admin setting "Require agents
  to turn on 2FA" decides. An agent who has none (or never finished choosing) signs in with the password and gets a session
  that may only set it up: every other route answers `403 two-factor-setup-required` until it is done (`GET /me` and
  `/me/two-factor` still work; `/me` shows `two_factor: {enabled, setup_required}`). To make the PHP panel require it as well,
  run `python manage.py two_factor require on` (it writes that admin setting).
- `GET /me/two-factor` (state, methods, `required`), `POST /me/two-factor {method: authenticator|email, password}` (the
  password is asked again; gives `{secret, otpauth_uri}` for the app, or mails a code) and `PUT /me/two-factor {code}` to
  confirm: only then is anything saved (`default_2fa` and the backend's row, as the PHP does), and the agent's **other sessions
  end** (the session fingerprint now includes the chosen method). Three wrong codes or 6 minutes end the attempt. `DELETE
  /me/two-factor {password}` turns it off, refused with `403 two-factor-required` while it is required.
- `DELETE /agents/{id}/two-factor` (administrators): removes an agent's second factor; the agent sets it up again at the next
  sign-in. Lost phone and no administrator left: `python manage.py two_factor reset <username>` (also `status`).
- The Authenticator method is a standard TOTP (SHA-1, 6 digits, 30 s). No QR image is drawn: the screen shows the key and an
  `otpauth://` link.

### Queues, searches and look-ups (`api/queues.py`, `queue_views.py`, `lookups.py`)

- `GET /queues`: the tree of queues the agent navigates by (`{id, name, hint, private, children}`: public queues, the agent's
  own, sub-queues nested, disabled ones hidden, in osTicket's order) and `saved`: the agent's own saved searches.
  `GET /queues/counts`: `{counts: {"<queue id>": number | null}}` for every queue and saved search, counted for the tickets
  the agent may see in one query. `null` is a queue whose count is not available (keyword searches, as osTicket shows "-",
  and queues with criteria not supported yet). Each worker caches the numbers 30 seconds (osTicket: 5 minutes);
  `?fresh=1` skips that.
- `GET /tickets?queue=<id>` lists a queue: its criteria and those it inherits from its parents (the `config` JSON of the
  `queue` row), without merged children (a linked child stays), in the queue's default sort unless `ordering` is given;
  `status` is applied on top only when sent. `GET /tickets?adv=<json>` does the same for the advanced-search dialog
  (`keywords`, `state`, `status`, `dept`, `topic`, `priority`, `source`, `agent`, `team` as id lists, `overdue`,
  `answered`, `assigned` as `set`/`nset`, `created`, `updated`, `closed`, `due` as a period such as `td`, `lw`, `tq`). Values
  that are not in the choices are dropped, as in the PHP. `GET /tickets/search-options` lists the choices.
- **Supported criteria**: status state/id, department, help topic, priority, source, agent, team, assignee (me, my teams,
  an agent, a team, assigned/unassigned, includes or not), overdue, answered, assigned, the four dates by named period,
  number, and keywords. A queue with any other criterion (custom-form fields, date comparisons other than periods, ...) is
  listed, but its tickets answer 422 and its count is `null`; nothing is guessed. **Not the same as the PHP**: keywords
  search the number, subject, user, and message title/text with `LIKE` (the PHP uses its search index); queue conditions
  (row colouring) and column layouts are not part of the list (the list returns tickets, not cells); `lw` on a Monday
  goes back to the Monday before, as the PHP does. The help desk's time zone (Admin Panel) sets the periods; the database
  is assumed to be in UTC.
- `POST /saved-searches {name, adv}` stores a private saved search (a `queue` row, title HTML-escaped as the PHP writes it);
  422 for a name already used or no criteria. `DELETE /saved-searches/{id}` deletes one of the agent's own (404 for anything
  else, so a shared queue cannot be deleted here).
- `GET /departments`: the active departments (the transfer targets). `GET /users/lookup?q=`: up to 8 known users by name
  or e-mail while typing a requester (two characters at least; needs the right to create tickets or the user directory).
  `GET /directory/agents?q=&dept=&sort=name|email|dept|phone|mobile|ext&dir=asc|desc`: the agents of the departments the
  agent sees (all of them with the "agents" visibility right), paged, with `departments` for the filter. Phone numbers are
  formatted as above.
- `GET /dashboard?start=YYYY-MM-DD&period=now|+7 days|+14 days|+1 month|+3 months&range=7|30|90` and
  `GET /dashboard/export?group=dept|topic|staff` (CSV, same period): activity per day, the KPI series, the performance
  numbers of the last `range` days against the `range` before, tickets by status, overdue events by weekday, tickets by
  source, the agents table and the three statistics tables (`api/dashboard.py`). Everything is limited to the agent's
  departments; the staff table also to the agent and, with the "stats.agents" right or as a manager, the agents of those
  departments. **Not the same as the PHP**: the plot counts only the agent's departments (the PHP counts all), the service
  and response times in the tables are hours per closed ticket (the PHP weights them by replies), event names are not
  translated.
- **Not done yet**: the queue editor (admin).

### Ticket extras (`api/exports.py`)

- `GET /tickets/export`: the same list as `GET /tickets` (same `status`, `assignee`, `q`, `ordering`, only tickets the agent
  may see, every page) as a CSV, streamed in batches of 500. UTF-8 with a byte order mark; the separator is `;` for languages
  that write decimals with a comma (from `Accept-Language`) and `,` otherwise, or `?delimiter=,` / `?delimiter=;`. Dates are in
  the agent's time zone. A cell that starts like a formula (`=`, `+`, `-`, `@`) gets a leading apostrophe, as in the PHP.
  The columns are osTicket's standard export columns (number, first message, dates, subject, from, priority, department,
  topic, source, status, SLA, due and closed dates, overdue, merged, linked, answered, agent, team, thread, reopen,
  attachment and task counts). With `?queue=<id>` the columns are those the queue exports (its `queue_export` rows, or its
  parent's when it inherits them), as in the PHP. **Not done**: custom-form columns (a custom column of a queue gives an empty
  column, the heading is kept).
- `GET /tickets/{id}/print?psize=A4&notes=1&events=1`: the ticket as a PDF (`Ticket-<number>.pdf`): the details, the custom
  forms, and the conversation, with the internal notes and the timeline only when asked. `psize` is Letter, Legal, A4 or A3;
  without it the agent's default paper size is used. The PDF is drawn by fpdf2 (pure Python) with DejaVu Sans, which the image
  installs (`fonts-dejavu-core`), so Greek and other scripts print. Without that font (a local run) the PDF falls back to a
  built-in Latin font and other characters become `?`. HTML messages keep their bold, lists, tables, links
  and the pictures of their own attachments (drawn from the stored file, never fetched; anything else is dropped). If a
  body cannot be laid out it is printed as text. **Not the same as the PHP**: the header shows the agent-panel logo of Admin Panel > Settings > Company, which the PHP printout does not, and italics print upright.
- `GET /tickets/{id}/archive?notes=1&tasks=1`: a ZIP (`ticket-<number>.zip`) with `<number>.pdf`, the ticket's attachments
  (not the inline pictures) and the files uploaded to the file fields of its custom forms in `<number>/`, and with `tasks=1` each task of the ticket as a PDF with its attachments under
  `<number>/tasks/`. File names are reduced to a single plain name and a repeated name gets ` (2)`.
  **Not done**: the files uploaded into custom-form fields.
- Both need only the right to see the ticket (a ticket the agent may not see is a 404), as in the PHP.

### Incoming e-mail (`api/mail/fetch.py`, `intake.py`, `parse.py`, `mailbox.py`, `autoreply.py`)

The port of osTicket's mail fetcher (`class.mailfetch.php`, `TicketApiController::processEmail`). It replaces the PHP cron
job: run `python manage.py fetch_mail --loop 60` (one pass without `--loop`; `--force` ignores the polling switch and the
fetch frequency) as a second process next to the backend.

- **Which mailboxes**: active `mailbox` accounts when Admin Panel > Emails > Settings has polling on, not fetched within
  their `fetchfreq` minutes, and, after 5 failures in a row, only every 10 minutes. IMAP (SSL, STARTTLS or plain) and POP3;
  password sign-in only. The password is decrypted like the SMTP one. Each pass reads the newest `fetchmax` (30 if empty)
  messages, marks them seen, then archives them (IMAP, folder set) or deletes them (`postfetch`). A fifth consecutive failure
  mails the admin address. Mail the intake refuses (banned, filter reject, ticket limit, unregistered sender) counts as
  processed, so it leaves the mailbox; an unreadable mail stays.
- **Finding the ticket**: a message-id this help desk signed (HMAC, the same `C...` ids the reply mail uses), any message-id
  seen before (passive threading, no auto-reply), the `Ref-Mid:` marker in the body, then `#number` in the subject when the
  sender is the owner or a collaborator. Only the owner, a collaborator or an agent who can see the ticket continues it;
  anybody else starts a new ticket. A closed ticket that cannot be reopened also starts a new one.
- **Continuing**: the owner or a collaborator adds a message (reopens a closed ticket, clears "answered", `client.reply`
  webhook, the New Message Alert to staff, the new-message auto-reply). An agent's mail becomes an internal note.
- **A new ticket**: the sender (new users and their `user` rows are created), the filters for the Email target and the
  receiving address (including "Use Reply-To" and "Send an Email"), the receiving address's department, topic and priority,
  else the help topic's and the defaults, number, SLA, forms, organisation collaborators, assignment from a filter, topic or
  account manager, a canned reply from a filter, `ticket.created` webhook, the new-ticket alert, and the `ticket.autoresp`
  auto-reply. Bounces, `Auto-Submitted`/`Precedence` mail and mail from one of the help desk's own addresses get no auto-reply.
- **Duplicates**: the `Message-ID` is stored in `thread_entry_email`, so a mail read twice is filed once.
- **Merged tickets**: a message for a child that was merged with combined or separate threads is filed on the parent (as
  `Ticket::postMessage()` does), marked as coming from the child's thread; its sender joins the parent as a collaborator. A
  linked (visual) child keeps its own messages.
- **Inline images**: a picture the HTML body shows with `cid:` (PNG, JPEG, GIF, WebP, BMP; never SVG) is stored as an inline
  attachment, the body then points at the stored file's key, and the thread shows it through the attachment download.
- **Quoted replies**: with Settings > Emails > "Strip quoted reply" on, everything from the reply separator on is dropped (plain and HTML bodies, only when text precedes it), together with pictures that were only in the dropped part.
- **Not needed here**: OAuth mailboxes (no mailbox of this help desk uses OAuth; such an account is skipped and logged).

### E-mail (`api/mail/`)

- A reply (`POST /tickets/{id}/entries`, `type: response`, with `reply_to` `all|user|none` and `signature`
  `none|mine|dept`) is e-mailed like `Ticket::postReply()` does: the `ticket.reply` template of the department's
  template group (variables `%{ticket.*}`, `%{recipient.name.first}`, `%{response}`, `%{signature}`, `%{company.name}`,
  `%{recipient.ticket_link}` ...), To the user, Cc the active collaborators, From the department's address, Message-ID,
  reply-separator and text/HTML parts as osTicket builds them. The answer carries `mail.sent` (`true`, `false` when
  no SMTP account accepted it, `null` when none was wanted); a mail failure is logged and never undoes the stored reply.
- **SMTP accounts** are the ones set in Admin Panel > Emails: the sending address's own account, then the default
  one; basic and no authentication. OAuth2 accounts are skipped (logged). There is **no PHP `mail()` fallback**: with
  no working SMTP account nothing is sent. The server certificate is verified (PHP does not); set
  `OST_SMTP_VERIFY_CERT=0` for a self-signed relay.
- **SECRET_SALT** is read from `ost-config.php`, mounted read-only (`OST_CONFIG_FILE`, default
  `/var/osticket-config/ost-config.php`; compose mounts the `osticket_config` volume), or set as `OST_SECRET_SALT`.
  It opens the stored SMTP passwords (`Crypto::decrypt`, checked against PHP-made ciphertext), signs Message-IDs
  (so the PHP mail fetcher still threads the user's answers) and the client-portal links in the mail (checked: the PHP
  accepts the tokens issued here). `OST_MAIL_ENABLED=0` stops all sending.
- Not sent yet: auto-replies, collaborator notices, staff alerts (new note, assignment, transfer), attachments and
  inline images, per-recipient copies; the recipients choice is not stored on the entry (`thread_entry.recipients`).

### Behind the web container (the reverse proxy)

Plan: **everything is ported before this goes to production**; there is no period with PHP and Django side by side
for real users. The proxy is therefore a development and testing aid, not the way production will run: it lets one
site answer both while routes are being ported, and lets the new routes be compared with the old ones on the same
data. `docker-compose.backend.yml` puts the backend behind the web container: Apache sends `/api/v1/...` to the
backend and every other address stays with PHP. The web container's entrypoint writes the proxy rules only when
`OST_BACKEND_URL` is set (it must look like `http://backend:8000`), and strips any `X-Forwarded-Proto` and `Proxy`
header a visitor sent. Set in `.env`:

- `BACKEND_ALLOWED_HOSTS`: the site's host name, as visitors type it (the proxy keeps the `Host` header).
- `BACKEND_FORWARDED_PROTO=https` when TLS is ended in front of the web container (otherwise it is derived from the
  connection); with such a proxy in front also `BACKEND_PROXY_HOPS=2`, so the client address is read from the right
  place in `X-Forwarded-For`. A wrong value here lets one visitor pretend to be another for the sign-in limits.
- `BACKEND_CSRF_TRUSTED_ORIGINS` only if the site is reached under several names.

**The old addresses.** `BACKEND_PAGES=1` also sends the addresses of the PHP pages to the backend (`api/oldlinks.py`):
the portal's pages (`index.php`, `view.php`, `status.php`, `kb/...`), the agents' old pages (redirected to `scp/app/`),
the logos and avatars. It is off by default, because people signed in through PHP are not signed in to Django.

Consequences of "port first, then switch": the backend's sign-in is the only sign-in in production, so no bridge to
PHP sessions is needed; agents get their Argon2 hash at their first sign-in after the switch, and the PHP change that
reads Argon2 (`class.passwd.php`) only matters while both run during development, or if the switch has to be rolled
back to the PHP site.

## Users and organizations

`api/users.py`, `api/organizations.py`, shared helpers in `api/directory.py`; views in `user_views.py` and
`organization_views.py`. Routes: `/users` (list, add, `/export`, `/import`, `/form`), `/users/{id}` (read, edit, delete),
`/users/{id}/account` (POST register, PUT edit, PATCH lock), `/password-reset`, `/activation`, `/organization`, `/notes`;
`/organizations` (list, add, `/lookup`, `/form`), `/organizations/{id}` (read, edit, delete), `/users`, `/notes`.
Bulk actions of the PHP screen are one request per user. The access mails link to the PHP portal's `pwreset.php`.

## Knowledge base and canned responses

`api/kb.py`, `api/canned.py`, attachments and translations in `api/kb_files.py`, views in `api/kb_views.py`. Routes:
`/kb` (home, `?q=`, `?topic=`, `?category=`), `/kb/categories`, `/kb/faqs` (+ `/form`, `/print`, `/attachments/{id}`),
`/canned-responses` (+ `/form`, `/bulk`). New files are sent as `/uploads` tokens in `new_files`; a token the text names
as `cid:<key>` becomes an inline picture. `?lang=` picks a translation.

## Checks (also run by GitHub on every change and weekly)

```bash
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
ruff check . && bandit -q -r config core osticket api tools -c pyproject.toml
pip-audit -r requirements.txt --require-hashes --disable-pip
python -m pytest
```

## The API

The new API is a proper REST API, not a copy of the PHP routes. **`docs/rest-api.md`** holds the rules every
endpoint follows (resources and verbs, pagination, errors as problem+json, sessions and CSRF, files, conflicts).

Today's PHP API is kept as an inventory so nothing is forgotten:

- `legacy/legacy-api.yaml` lists the 188 routes the React screens call (155 staff panel, 6 sign-in, 27 customer
  portal), each with the PHP address it replaces (`x-legacy`). 13 of them are reviewed against the code and the
  frontend types (`x-reviewed: true`, and `x-verified` says whether a real answer of the running site was
  compared); the rest were generated by reading the PHP, so names are right and types are not confirmed.
  Read the code before relying on one.
- `legacy/rest-map.yaml` says where each of the 188 goes in the REST API, or why it is retired.
- `tests/test_legacy_inventory.py` fails when a PHP route, or a route the frontend calls, is missing from the
  inventory; `tests/test_rest_map.py` fails when a route has no place in the map or a path breaks the rules
  (verbs in paths, wrong namespace). `tools/extract_routes.py` is the reading aid behind the first test.
- Once the Django code exists, `openapi.yaml` is generated from it and the legacy files go away with the last
  PHP route.

## The API for other programs (`api/external/`)

The addresses osTicket's `api/http.php` answered (also with `http.php/` in front), with the API keys of Admin → Manage →
API keys sent as `X-API-Key`. JSON only; errors are problem+json like the rest of the backend.

| request | permission of the key |
|---|---|
| `POST /api/tickets.json` (the answer is the ticket number, as text) | can create tickets |
| `GET /api/tickets/list.json`, `/api/tickets/{number}.json`, `/api/tickets/{number}/attachments/{file_id}` | `read` |
| `POST /api/tickets/{number}/reply` | can reply to tickets |
| `POST /api/tickets/{number}/assign` | `assign` |
| `GET /api/tickets/topics`, `/departments`, `/teams`, `GET /api/lists` | `meta` |
| `POST /api/lists/{id}`, `GET`/`POST /api/filters`, `PUT`/`DELETE /api/filters/{id}`, `GET /api/filters/fields` | `manage` |
| `POST /api/tasks/cron` | can run cron |

Differences from PHP:

- A reply needs `staffId`: it is written by that agent. The agent's role is not checked, as before.
- A key limited to departments or help topics is limited on every ticket request, not only on creation: other tickets are
  "not found", and a reply cannot move a ticket outside the limits.
- No XML, and no `tickets.email` (e-mail is read over IMAP).

`manage.py ensure_tables` (run at start-up) adds the API key columns and the service status tables that PHP only made when
first used.

## Commands (what PHP's `manage.py` did)

| command | actions |
|---|---|
| `agent` | `list`, `export`, `import` (`--welcome` e-mails a link to set a password) |
| `user` | `list`, `export`, `import` (`--org`), `activate` (`--send-mail`), `lock`, `set-password` |
| `org` | `export`, `import` |
| `list` | `show`, `export`, `import` (`--id`) |
| `file` | `list`, `backends`, `dump`, `load`, `zip`, `migrate` (`--to`), `expunge` |

`python manage.py <command> --help` lists the options. Without `-f` the CSV is read from standard input and written to
standard output (`docker compose ... exec -T backend python manage.py user import < users.csv`). Unlike PHP, `activate`,
`lock`, `set-password` and `expunge` refuse to run on everything unless told which (`--all` for users).

Not ported: `agent login`/`backends`, `file export`/`import` (PHP's own stream format; use `file zip`, or back up the
database), `export`/`import` of the whole database (`mysqldump`), and the developer tools (`deploy`, `unpack`, `package`,
`serve`, `i18n`, `test`).

## Packages

`requirements.in` lists the direct dependencies; `requirements.txt` pins every package, indirect ones included,
with hashes, and the Docker build installs with `--require-hashes` (a tampered or swapped package fails the
build). To update, edit `requirements.in` and regenerate both files with pip-tools:

```bash
pip-compile --generate-hashes --strip-extras --allow-unsafe -o requirements.txt requirements.in
pip-compile --generate-hashes --strip-extras --allow-unsafe -o requirements-dev.txt requirements-dev.in
```

Django 5.2 is the long-term-support release (security fixes until April 2028); the next one is 6.2 (2027).

## Security defaults

No secret has a default (a missing `DJANGO_SECRET_KEY` stops the start); debug is off; HTTPS redirect, secure
cookies and HSTS are on unless `DJANGO_DEBUG=1`; passwords use Argon2 with a 12-character minimum; every API
route requires a login unless it says otherwise, JSON only, with request limits; the container runs as a
non-root user with a read-only filesystem and no extra capabilities, and publishes its port on 127.0.0.1 only.
The request limits count per worker process (three of them), not across all.

## Sign-in extras: forced password change, language, single sign-on

- **Forced password change**: an agent flagged `change_passwd` signs in, but the session is limited (`403 password-change-required`)
  to `GET /me` and `PUT /me/password`; a successful change lifts the limit and clears the flag. The React app shows a full-page
  "choose a new password" screen first, then the two-factor setup if that is still due.
- **`PATCH /me {language}`**: the user menu's language switch; only the languages the help desk offers.
- **Single sign-on** (`api/sso.py`): the OAuth2/OpenID Connect plugin's providers for agents. `GET /auth/external` lists them,
  `/auth/external/{id}/start` redirects (state + PKCE), `/auth/external/{id}/callback` signs in the active agent whose username
  (or email) matches what the provider returns. Nothing is created. Register `<host>/api/v1/auth/external/{id}/callback` at the
  provider. Two-factor rules are the same as the password sign-in. The React sign-in still uses the PHP buttons: a Django-only
  session is not enough while the other screens still need PHP, so that switch waits for the rest of the port.
- **LDAP** (`api/ldap_auth.py`, `ldap3`): agents whose `backend` is `ldap` are checked against the directories of Admin →
  Settings → LDAP (`api/admin_ldap.py`, `/api/v1/ldap`). They are stored where the "LDAP Authentication and Lookup" plugin
  stored them (`servers`/`domain`, `tls`, `bind_dn`/`bind_pw`, `search_base`, `schema` `msad`/`2307`/auto), so an existing
  setup shows up there. The server's certificate is checked (`verify_cert`, on unless switched off), and the stored
  password of the search account has to be typed again when the server or the account changes. As in the plugin: bind as the DN from the schema, else find the user with the search account and bind
  as that DN. `DOMAIN\\user` works. The plugin's DNS SRV discovery is not ported (the domain is used as the host). Tried against OpenLDAP
  (plain, StartTLS and ldaps); not against Active Directory. Nothing is created: the agent must exist here.
- **Handoff to the classic panel** (`GET /auth/handoff`, PHP `signin-api.php?r=handoff`): the React sign-in now signs in to Django
  only (password, LDAP, single sign-on, second factor, forced password change, two-factor setup) and then asks PHP to open its own
  session. PHP calls Django from the web container with the browser's own `ost_api_session` cookie; Django names the agent only
  when nothing is pending. PHP then logs that agent in without a second PHP code. The handoff checks the PHP bot check for the password
  form only when Django's own plugin did not already (`bot_checked`).
  Without a Django session (backend down, an agent Django cannot sign in) the old PHP password sign-in is used.
  Sign-in, its texts (`GET /auth/config`) and logout also work with no PHP at all: the handoff is then skipped.

## Plugins

Plugins are `.zip` files with `plugin.json` and `plugin.py`, written against `osticket_plugin/`. An administrator uploads
one (`POST /api/v1/plugins`), confirms it with their password (`.../{id}/install`), adds an instance and enables it.
No restart is needed. `GET /api/v1/plugins/starter-kit?template=ticket-action|notification|check&id=&name=` gives a
working one with `AGENTS.md` for a coding agent and tests that run without a help desk.

A plugin is code with full access to the database and the server, so only upload what you trust. They are kept in the
`osticket_plugins` volume; `BACKEND_PLUGINS_ENABLED=0` starts with all of them off. PHP `.phar` plugins do not run.
Handlers run inside the request (or worker loop) that caused the event, so keep them quick.

### Ported plugins (`plugins/`)

The PHP plugins rewritten for this format. Pack one with `python -m osticket_plugin pack plugins/<id>` and upload the zip.

| Plugin | Notes |
|---|---|
| `audit` | records sign-ins, changes and views in `ost_audit` (created at start-up where it is missing); Admin > Audit Logs and the histories of tickets, agents and users read it, with CSV export |
| `password-policy` | can only be stricter than the built-in rules (12 characters and more) |
| `passthru` | the proxy must send the user name and a shared secret; `POST auth/sessions/passthru` or `portal/sessions/passthru` |
| `turnstile`, `recaptcha` | one setting per form: agent and user sign-in, guest ticket, registration, password reset (both sides), status subscription. The React screens read `GET auth/challenges` and send the answer as `challenge`. If both are enabled, only one passes: use one. |
| `storage-fs` | the folder must be mounted into the backend container (it runs read-only) |
| `storage-s3` | keys and folders as the PHP plugin wrote them |
| `project-head-sync` | the e-mail text is a setting |

2FA, LDAP and OAuth2 / single sign-on are built in and need no plugin.

## Languages

`backend/locale/<code>/` holds a language: `LC_MESSAGES/django.po` (screen and server texts) and `email/` (the stock
texts of the message templates). A site that moves over with its own language pack turns it into these files with:

    python manage.py convert_language_packs /path/to/el.phar --out /tmp/locale

A site's own languages, and its changes to the built-in ones, go in `locale/` next to the compose files, laid out the
same way; they need no rebuild.
