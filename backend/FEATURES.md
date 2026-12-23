# Django port: what is done, what is left, and how it compares with PHP

Checked against the code on 2026-12-23. Read this first when picking the work up again. **`legacy/ported.yaml` says which PHP routes are already ported (do not read their PHP again) and which are todo**; refresh it with `python manage.py ported_routes --write [--todo]` (a test fails if it is stale). Details are in `README.md`; routes are in `api/urls.py`.

```
/api/v1  (Django 5.2 + DRF, managed=False models on the osTicket tables, problem+json errors)
|
+-- Sign-in and session      api/auth.py, passwords.py, throttle.py, clientip.py
|     auth/config (CSRF token), auth/sessions (+current), me, me/password
|     osTicket password formats (bcrypt, argon2) read back; signed-cookie sessions; login throttling
|
+-- Who sees what            api/permissions.py, visibility.py
|     role permissions per department/assignment; assigned-only agents
|     visible = assigned, own teams, own departments (+managed, sub-depts), referrals (agent/team/dept, merged child)
|
+-- Tickets
|   +-- Read                 views.py, ticket_views.py
|   |     list (status, assignee, q, ordering, paging), detail (+lock, banned, close_blocker), options, reply-options
|   +-- Create               create.py, filters.py, sla.py
|   |     create-options, help-topics/{id}/form, POST /tickets
|   |     ticket filters (rules + actions), org members as collaborators, account manager, topic default assignee
|   |     response on creation, new-ticket notice, SLA / est_duedate, ban-list check, ticket numbers (random/sequence)
|   +-- Change               actions.py, fields.py, locks.py
|   |     status (required-on-close fields, open tasks, topic), assign, claim, overdue, answered flag, bulk
|   |     field edits (topic, sla, source, duedate, custom form fields), ticket lock
|   +-- Conversation         actions.py (post_entry), richtext.py, files.py
|   |     reply / note, html sanitiser (nh3), uploads, attachments + download, recipients stored on a reply
|   |     assignment comment note, canned-response text, min reply length, banned-owner reply refused
|   +-- People               actions.py, banlist.py
|   |     requester, collaborators, ban / unban
|   +-- Groups               merge.py, relations.py
|   |     merge (combine / separate), link, unlink, re-organise groups, GET relations (family, tasks, banned, can)
|   +-- Move / delete        transfer (+SLA recompute), delete (incl. merged children)
|
+-- Tasks                    api/tasks.py, task_views.py, mail/task_alerts.py
|     list (queues, search, sort, stats) + CSV, detail, create, reply/note, close/reopen (notes the ticket), assign, claim,
|     transfer, delete, custom fields, bulk, PDF, attachments, the four task alerts, agents' replies by e-mail
+-- Sign-in steps            api/twofa.py, signin.py, translations.py, mail/system.py
|     POST /auth/sessions/two-factor (email + authenticator), /auth/password-resets (+ PUT {token}), GET /translations
+-- My profile               api/profile.py
|     GET/PATCH /me/profile (settings + picker options, language), avatar, signature pictures
+-- Other sign-ins           api/ldap_auth.py, sso.py, portal_sso.py, plugin_signin.py
|     LDAP agents, OAuth2/OpenID for agents and users, pass-through, captcha on the public forms, forced password change
+-- Audit log                api/audit.py, plugin_activity.py
|     list with filters, ticket/agent/user histories, CSV export; records changes, views and sign-ins
+-- Queues and look-ups     api/queues.py, queue_views.py, lookups.py
|     GET /queues, /queues/counts, GET /tickets?queue=|adv=, /tickets/search-options, saved searches (POST/DELETE),
|     per-queue CSV export columns, GET /departments, /users/lookup, /directory/agents
+-- Ticket extras            api/exports.py
|     GET /tickets/export (CSV of the list), /tickets/{id}/print (PDF, fpdf2), /tickets/{id}/archive (ZIP)
+-- Staff alerts, webhooks   api/mail/alerts.py, webhooks.py, hooks.py (manage.py process_webhooks retries)
|     new ticket, assignment, transfer, note/reply activity; ticket.created/closed, staff.reply/note
+-- Incoming e-mail          api/mail/fetch.py, intake.py, parse.py, mailbox.py, autoreply.py (manage.py fetch_mail --loop 60)
|     open-tickets limit (system log + overlimit notice), collaborator notice (api/mail/notices.py; for non-mail origins)
+-- Overdue                  api/overdue.py (manage.py check_overdue --loop 300), alert in api/mail/alerts.py, api/syslog.py
+-- Housekeeping             api/housekeeping.py (manage.py housekeeping --loop): locks, logs, drafts, files, reset tokens
+-- Workers (compose)        docker-compose.backend.yml profile 'workers': mail, webhooks, overdue, housekeeping containers
+-- E-mail                   api/mail/
|     reply mail + new-ticket notice (ticket.reply / ticket.notice templates), attachments, SMTP send,
|     osTicket Message-IDs and access-token links, template variables
|
+-- Data model               osticket/models/  (every ost_ table; LegacyForeignKey: 0 = none, write None not 0)
+-- Tests                    tests/  (sqlite via config.settings_test; 645 passing)
```

## Users and organizations

- Users: directory (search by name, address, organization or phone; sorting), profile with custom fields, add, edit, CSV
  export and import (all rows or none), notes, organization.
- Accounts: register (mails the activation link), edit, lock/unlock, password reset and activation mails.
- Removing a user is refused while they have tickets, unless the tickets are deleted too (needs `ticket.delete` on each).
- Organizations: list, profile with custom fields, domain, account manager, sharing, collaborator flags, primary
  contacts, members, notes, delete (members stay, without an organization).
- Permissions are the agent's `user.*` and `org.*`; administrators get no bypass, as in PHP. The ticket lists on these
  pages only show tickets the agent may see.

## Client portal (`api/portal*.py`, routes under `/api/v1/portal`)

- Its own sign-in in the same signed cookie (key `portal`, checked again on every request): account, ticket number with
  its address (mails a link when addresses must be verified), or the signed link of a mail. No agent sign-in is used.
- Home, pages and the public knowledge base; offline and login-required settings.
- Registration (starts working through the mailed link), password reset, profile, password and e-mail address change.
- The user's tickets (own, shared by the organization, collaborating), thread without internal notes, replies with files,
  editing the fields left open to users.
- Opening a ticket with help-topic fields and filters; guests get a captcha (`enable_captcha`) and a rate limit.
- Status page, subscriptions (double opt-in) and the monitoring heartbeat. PDF print of a ticket without internal details.
- Single sign-on through the OAuth2 plugin's providers for end users (`portal/auth/{id}/...`); a first sign-in registers
  the account unless registration is disabled. Register `<host>/api/v1/portal/auth/{id}/callback` at the provider.
- Mails still link to the PHP page names (`view.php`, `pwreset.php`, `email-change.php`, `status.php`): the React routes
  must answer those addresses at the switch.

## Knowledge base and canned responses

- Home, category and search views; categories (one level of sub-categories) and articles with visibility, help topics,
  attachments, inline pictures, translations into the configured languages and PDF print.
- Writing needs `faq.manage`; an agent without all-department access does not see articles filed only under help topics
  closed to them.
- Canned responses per department (`canned.manage`), with attachments; one used by a ticket filter can't be deleted.
- Deleting a category deletes its articles; its sub-categories move to the top.

## Administration

- Plugins (`plugins`): upload, install and update without a restart, roll back, instances with settings, events and
  before-save checks, starter kit. See README.md.

- Mailbox and SMTP sign-in (`emails/{id}/authentication`): user name and password, tried against the server before they
  are kept, encrypted as osTicket does; never sent back. OAuth2 mailboxes are not supported (not planned).

- Settings (`GET`/`PUT /settings/{group}`: kb, agents, users, tasks, emails, tickets, system): only the values sent
  change; choices, recipients of an active alert and the ACL lock-out are checked.
- SLA plans, banned addresses, API keys (with rotation) and site pages: `/sla-plans`, `/ban-rules`, `/api-keys`,
  `/pages`, each with `form`, `{id}` and `bulk`. Pictures in a page body are kept as its attachments.
- Help topics, ticket filters, system e-mail addresses (with mailbox and SMTP settings), e-mail template sets and
  webhooks: `/help-topics`, `/ticket-filters`, `/emails`, `/template-sets`, `/webhooks`. A message a set has not saved
  shows and sends osTicket's own text. `/emails/{id}/test` sends a test message and `/emails/{id}/mailbox-check` signs
  in to the saved mailbox.
- Company profile and default pages (`/settings/pages`); attachments are stored in the database.
- Custom lists and their items (`/lists`, `/lists/{id}/items`, with sort and CSV import); ticket statuses are the items
  of the status list.
- Custom forms and the property fields of lists (`/forms`): add, change and remove fields, and the settings of each
  field (`/forms/{formId}/fields/{id}/configuration`: visible, required, editable, help text, per-type options). A
  field with answers is only taken off its form. The PHP panel's flat search table is not rebuilt when fields change.
- Queue editor (`/queues`, `/queues/form`, `/queues/preview`, `/queues/bulk`, column and sort definitions). Only criteria
  the ticket search can evaluate are offered; others already in a queue are kept. Dates typed into custom fields cannot
  be searched.
- Issues and system status (`/issues`): issues, their updates, services with health checks (run by the housekeeping
  worker), subscriber mails and the public-page switch. The links in those mails and the heartbeat address still point
  at the PHP `status.php`, until the public status page is ported.
- Logos and login backdrops (`/settings/logo`): upload, choose which one each place uses, delete.
- Business hour and holiday schedules (`/schedules`, entries, clone, `/schedules/{id}/diagnostic`).
- Administrators only: agents, teams, roles and departments (list, view, add, edit, bulk actions), CSV export of agents and
  of a department's members.
- One active administrator always remains; nobody can disable or delete their own account.
- A new agent gets a password or a mail to choose one; a changed password ends that agent's sessions.
- Deleting an agent releases their tickets and keeps their thread entries under their name. Deleting a department moves its
  tickets and tasks to the default one; a department with agents and a role in use stay.
- System logs (filter, read, delete), information page (versions, database size, language packs), check for a new release.
- Asset Manager: JPG, PNG, GIF and WebP images in the site's `/images/` folder, at most 5 MB each.

## Left to do

**A. Needed before PHP can be removed**
1. External API (`/api/...` with an API key): create a ticket, list, read, reply, assign, attachments, help topics,
   departments, teams (`osTicket/upload/api/http.php`). Django manages the keys but answers none of these.
2. The remote cron address (`api/cron.php`). The workers cover what cron does. Mail piping (`api/pipe.php`,
   `/api/tickets.email`) is dropped: mail comes in over IMAP/POP fetching.
3. A new installation: the database is still created by PHP's `setup/`, which `docker-entrypoint.sh` calls.
4. Database upgrades: the models are `managed = False` and nothing in Django changes an existing schema.
5. Command-line tools (`manage.php`: agent, user, organization, export, import, list, upgrade ...): decide which are
   still wanted.
6. Settings screens for LDAP and OAuth2. Signing in works from the settings already in the database, but they can no
   longer be changed: the old plugin screens are gone and no new plugin replaces them.
7. Public addresses: the PHP page names, the mail links, the logos and avatars answer from Django
   (`api/oldlinks.py`, off until the switch: `BACKEND_PAGES=1`). Still on PHP: `file.php` (its links expire after a
   day), the print link of a ticket and the portal's translations fallback. At the switch the images, styles and built
   screens in `osTicket/upload` must keep being served, and `SECRET_SALT` kept, or old ticket links stop working.
8. The switch itself: workers on by default, PHP fallbacks removed from the React code, PHP removed.

**B. Missing features**
- `openapi.yaml` with a test against drift, and consistent error codes.

**C. Differs from PHP**
- Keyword search uses `LIKE` and orders by where it matched, not osTicket's search index.
- Some audit descriptions are shorter (a settings change shows the setting's name, not its label).
- Overdue tasks are flagged and alerted (PHP never did); tasks more than a day late are flagged without mail.
- Plugin setting labels show in English on Greek screens; some server error texts may too (not checked).

**D. Not tested**
- In a browser: password reset, forced password change, a new plugin version and roll-back, portal registration and
  access links, a visual pass of the portal, LDAP and OAuth2 against a real provider.
- A large or migrated database, and a database time zone other than UTC.
- No tool resets agents locked out of the PHP panel after an Argon2 rollback (matters only if PHP is used again).

## Comparison with the PHP panel on `main` (2026-12-23)

Compared by reading code: the settings, permissions, e-mail templates, scheduled jobs and the agent panel's AJAX actions.
Not compared screen by screen in two running panels.

**Security settings the admin screens save** (access list, session binding and limits, password expiry, sign-in alerts,
the "mark answered" and "release" permissions): applied by Django (`api/security.py`, `api/throttle.py`).

**Agent features:** nothing from the comparison is missing. Done since: referrals, editing and resending a ticket entry,
autosaved drafts (`api/thread_tools.py`), bulk transfer, delete, merge and link, searching all tickets with `search.all`,
a ticket or task from a message (`api/from_entry.py`), editing task entries, a user's new ticket, exporting the tickets
of a user or organization, adding and removing forms (`api/record_forms.py`), upload fields on users, organizations and
tasks, and importing users from LDAP (`api/ldap_auth.py`).

**Missing admin features**
- [x] Add and edit ticket and task number sequences (`api/admin_manage.py`, `/sequences`; Manage > Number Sequences).
- [x] Translations of help topics, forms, lists, ticket statuses and pages (`api/admin_translations.py`,
      `api/content_i18n.py`), stored as PHP stores them. Not translated: exports, PDFs, e-mails and department names.
- [ ] LDAP and OAuth2 settings (A6 above).

**E-mail:** people in To and Cc join as collaborators, the mail's priority header, a filter's canned auto-reply
(`ticket.autoreply`, with its files) and the DNS check of addresses (`api/mail/domain.py`; it lets an address through
when DNS cannot be reached) work as settings say. Task entries have no re-send: PHP
mails only the task's collaborators, and no screen adds any to a task.

**Differences that are probably fine** (decide): password rules come from Django and the password-policy plugin, not the
`*_passwd_policy` settings; new files go to the storage plugin ticked for it, not `default_storage_bk`, so that box must
be ticked when a site moves over; date and time format settings were not checked.

**Also still open:** the external API, installer, upgrader and command line (A1-A5).
