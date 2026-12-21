# What the Django backend does today (map, keep it current)

Read this first when picking the work up again. Details are in `README.md`; routes are in `api/urls.py`.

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
+-- E-mail                   api/mail/
|     reply mail + new-ticket notice (ticket.reply / ticket.notice templates), attachments, SMTP send,
|     osTicket Message-IDs and access-token links, template variables
|
+-- Database rights          api/grants.py (the one list), manage.py check_grants [--sql|--warn], tools/apply-grants.sh
+-- Data model               osticket/models/  (every ost_ table; LegacyForeignKey: 0 = none, write None not 0)
+-- Tests                    tests/  (sqlite via config.settings_test; 421 passing)
```

## Not done yet
- E-mail: nothing planned is missing; the collaborator notice only fires for messages that do not come by mail (portal/API, not ported).
- Areas: tasks, users and organizations, knowledge base + canned-response management, admin and settings, issues, client portal.
- Cross-cutting: openapi.yaml + drift test, React screens on /api/v1, language handling (error codes, per-user language), the single production switch.
