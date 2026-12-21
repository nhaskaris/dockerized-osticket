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
+-- Tests                    tests/  (sqlite via config.settings_test; 449 passing)
```

## Not done yet (144 of 188 routes todo, 41 ported, 3 retired, see `legacy/ported.yaml`; `legacy/rest-map.yaml` is the full checklist)

**Run it for real**
- Cron plugin signals (service health checks, update check) come with the issues and admin areas; `ensureCdataTables`
  stays out (schema changes). Make the workers the default at the production switch.
- No tool to reset agents locked out of the PHP panel after an Argon2 rollback (only matters if PHP is ever used again);
  nothing tested yet on a large or migrated database or with non-UTC database time zones.

**Tickets and sign-in**
- Dashboard: `GET /dashboard` and `/dashboard/export` (the report engine and statistics).
- Queue editor routes (admin): `/queues/{id}`, `POST/PATCH /queues`, `/queues/preview`, columns and sorts.
- Queue criteria not supported yet (custom-form fields, date comparisons other than periods): those queues answer 422.
  Keywords use `LIKE`, not osTicket's search index. Custom-form columns in the CSV export come out empty.
- Sign-in: setting 2FA up / resetting it, `PATCH /me` language; agents with LDAP/SSO or a forced password change still get
  `403 sign-in-not-supported`.
- Gaps in built routes: a reply to a merged child stays on the child; inline images arrive as ordinary attachments;
  PDF is plain text; ZIP lacks custom-form uploads; phone numbers stored as typed; language list shows codes.

**Areas not started**
- Tasks (~10 routes): list, detail, create, entries, close/reopen, assign/claim/transfer/delete, fields, bulk, print, alerts.
- Users and organizations (~17): CRUD, lock/unlock, password reset, notes, import, members, lookups.
- Knowledge base and canned responses (~16).
- Issues (~9): CRUD, updates, notification tests, services.
- Admin (~45): agents, teams, roles, departments (full CRUD and bulk), logs, assets, system status, audit export, generic
  manage and settings routes, API keys, schedules, email accounts and OAuth, forms, plugins, templates, `PUT /settings/{group}`.
- Client portal (27): home, pages, public KB, sign-in/register, profile, tickets, open a ticket, status check. (The
  collaborator notice only fires for portal/API messages, so it stays inert until then.)

**Cross-cutting**
- `openapi.yaml` + drift test, error codes and per-user language, moving each React screen from `app-api.php` to
  `/api/v1`, the single production switch, then removing the PHP code.

Suggested order: compose services, dashboard, tasks, users/orgs, knowledge base, admin, portal.
