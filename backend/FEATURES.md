# What the Django backend does today (map, keep it current)

Read this first when picking the work up again. **`legacy/ported.yaml` says which PHP routes are already ported (do not read their PHP again) and which are todo**; refresh it with `python manage.py ported_routes --write [--todo]` (a test fails if it is stale). Details are in `README.md`; routes are in `api/urls.py`.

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
|     GET/PATCH /me/profile (settings + picker options), PUT /me/avatar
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
+-- Database rights          api/grants.py (the one list), manage.py check_grants [--sql|--warn], tools/apply-grants.sh
+-- Data model               osticket/models/  (every ost_ table; LegacyForeignKey: 0 = none, write None not 0)
+-- Tests                    tests/  (sqlite via config.settings_test; 644 passing)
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

## Not done yet (5 of 189 routes todo, 179 ported, 5 retired, see `legacy/ported.yaml`; `legacy/rest-map.yaml` is the full checklist)

**Run it for real**
- The cron update check comes with the admin area; `ensureCdataTables`
  stays out (schema changes). Make the workers the default at the production switch.
- No tool to reset agents locked out of the PHP panel after an Argon2 rollback (only matters if PHP is ever used again);
  nothing tested yet on a large or migrated database or with non-UTC database time zones.

**Tickets, tasks and sign-in**
- Overdue tasks are flagged and alerted by the overdue worker (new: the PHP panel never did). Tasks already more than
  a day late are flagged without mail.
- Queues filter on requester (name, e-mail, organisation), SLA plan, IP address, merged/linked and the thread,
  attachment, collaborator, task and reopen counts; other related-record columns answer 422. Keywords use `LIKE` (words and "quoted phrases"); results are
  ordered by where they matched (number, subject, requester, conversation), not by osTicket's search index.
- Sign-in: Agents with LDAP/SSO or a forced password change still get
  `403 sign-in-not-supported`.
- Custom upload (`files`) fields take files on tickets (agent: upload tokens; portal: `field-<id>` parts), stored as
  osTicket stores them, under the field's type, size and count rules and the help desk's allowed types. Forms of users,
  organisations and tasks take no files yet, and filters don't see them.

**Areas not started**
- Plugins: no screens of their own, no React screen for managing them and no captcha widget on the screens yet; audit has no viewer or export.
- Rest of admin: diagnostics, audit export (the PHP original is `plugins/audit.phar` on `v2`).
- Client portal gaps: the React screens themselves.

**Cross-cutting**
- `openapi.yaml` + drift test, error codes and per-user language, moving each React screen from `app-api.php` to
  `/api/v1`, the single production switch, then removing the PHP code.

Suggested order: the remaining admin routes, plugins last.
