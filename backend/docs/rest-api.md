# The REST API of the Django backend

The PHP API (188 routes, see `legacy/legacy-api.yaml`) was built around the screens: one route per button
(`adminagentsave`, `adminagentmass`, `taskact`). The Django backend does not copy it. It exposes resources with the
standard HTTP verbs, and the React screens move to it one group at a time (`legacy/rest-map.yaml` says where each
old route goes). This page is the set of rules every endpoint follows; change a rule here first, then in code.

## Resources and verbs

- **Nouns, plural, kebab-case, under `/api/v1`**: `/tickets`, `/tickets/{id}/entries`, `/help-topics`. No verbs in
  paths and no `save`, `list`, `mass`, `act`, `add` (a test checks this).
- **GET** reads (never changes anything), **POST** creates, **PATCH** changes some fields, **PUT** replaces a
  whole sub-resource that has no other state (a password, an avatar, a setting group), **DELETE** removes.
- **Changing state is changing a field**: closing a ticket is `PATCH /tickets/{id} {"status": 3}`, assigning is
  `PATCH {"assignee": ...}`; the answer is the updated ticket. A real command that is not a field (merge, transfer,
  rotate a key, reset a password) is `POST /<resource>/{id}/<verb>`.
- **Bulk**: `POST /<collection>/bulk` with `{"ids": [...], "patch": {...}}` or `{"ids": [...], "action": ...}`;
  the answer lists the outcome per id, because each item is checked on its own.
- **One handler per resource**: a DRF viewset with a serializer, so the Manage menu's 15 kinds share one base
  class instead of one switch statement.
- **Two audiences, two namespaces**: agents and administrators use `/api/v1/...`, customers use
  `/api/v1/portal/...`. They see different data with different rules and never share a route.

## Reading

- **Lists** answer `{"count": n, "next": url|null, "previous": url|null, "results": [...]}` with `?page=` and
  `?page_size=` (at most 100).
- **Filtering and sorting** by query parameters named after the fields: `?status=open&assignee=7&q=text&ordering=-created`.
  A saved view is a resource: `GET /tickets?queue=12`.
- **Pickers** (lookups while typing, option lists) are `GET /<resource>/lookup?q=` and `.../options`, and
  return only what a picker needs.
- **Forms are data**: `GET /<resource>/form` (and `/{id}/form` for existing ones) describes the fields a screen
  must draw, as today, because osTicket's custom forms cannot be hard-coded.
- **Dates** are ISO 8601 in UTC (`2026-12-16T09:30:00Z`); the screen formats them for the person. Today the PHP
  sends pre-formatted text, so this is one of the frontend changes that comes with the move.
- **Text for people** (messages, labels) is already translated by the server for the language of the session
  (`Accept-Language`, or the person's own setting).
- **What the person may do** travels with the data: a ticket carries `can: {reply, assign, close, ...}`, computed
  by the server with the same permission code the write endpoints use.

## Writing

- JSON bodies; a field not sent is left alone on PATCH.
- **Files** are uploaded first, `POST /uploads` (multipart) returns an id, and the entry or form refers to the id.
  This replaces today's multipart-with-a-`payload`-field.
- **Rich text** is sent as HTML and sanitised on the server; the stored and returned HTML is the sanitised one.
- **Conflicts**: a resource that two people edit (tickets, KB articles) returns an `ETag`; PATCH with `If-Match`
  answers `412` when someone else changed it in the meantime.

## Errors

RFC 9457 `application/problem+json`, always, including CSRF failures and 404s:

```json
{"type": "https://…/problems/validation", "title": "Validation failed", "status": 422,
 "detail": "Response required", "errors": {"text": ["Response required"]}}
```

`401` not signed in, `403` signed in but not allowed (never used to hide that something exists: ask for what the
person may not see and get `404`), `404` not found or not visible, `409` state conflict, `412` stale `If-Match`,
`422` invalid fields, `429` too many requests. The PHP's `{"error": code, "message": text}` is retired.

## Signing in and security

- **Session cookie + CSRF token**, because the screens are served from the same site: `POST /auth/sessions`
  signs in (two-factor is a second `POST /auth/sessions/two-factor`), `DELETE /auth/sessions/current` signs out,
  `GET /me` says who is signed in with permissions and language. The CSRF token comes from a cookie and is sent
  back as `X-CSRFToken` on every unsafe request. No tokens in `localStorage`.
- Staff passwords stay bcrypt-checked so agents keep their passwords; new hashes are Argon2.
- Every endpoint declares its permission class; the default is "signed in" and an endpoint that is public says so.
- Throttling per client on sign-in, password reset and ticket creation.

## The OpenAPI file

`openapi.yaml` is **generated from the code** (drf-spectacular) and committed, and a test fails when the
generated file differs from the committed one, so every change to the API shows up in review. The hand-written
`legacy/legacy-api.yaml` is the inventory of what exists today and goes away when the last route has moved.

## Moving from the PHP routes

The frontend keeps one function per call in `api.ts` and `capi.ts`. A screen group moves like this: the Django
endpoints for it are built and tested, `api.ts` for that group is pointed at them (adapting dates and the error
shape once, in one place), and the old routes of the group are deleted from the PHP. Until then a reverse proxy
sends the old addresses to PHP and `/api/v1` to Django. `legacy/rest-map.yaml` is the checklist.
