dockerized-osticket
====================

A help desk built on osTicket's database, running in Docker: a Django backend, React screens for agents and end users,
MySQL and a small nginx. There is no PHP on this branch (`django-backend`); the `main` and `v2` branches still have it.
An existing osTicket site moves here with its data.

## First install

Docker with Compose v2 is needed.

```bash
cp .env.template .env
```

Fill in the administrator, the passwords and the two random texts in `.env`, then:

```bash
docker compose up -d --build
```

The empty database is set up at the first start. Open `http://localhost:8080/scp/` (agents) or `http://localhost:8080/`
(end users). Signing in from any other address needs **HTTPS**, ended by a proxy in front of the web container.

```bash
docker compose logs -f
```

```bash
docker compose down
```

**Security defaults.** The database is not published on the server and has no internet access (add
`docker-compose.db-port.yml` if a tool on the server must connect). A new database is not created with an empty or
default password. A new `.env` has `WEB_BIND=127.0.0.1`: set it to the address your proxy connects to, or `0.0.0.0`,
before others use the site. The containers are read-only, keep only the Linux capabilities they need, have memory and
process limits (`DB_MEM_LIMIT`, `BACKEND_MEM_LIMIT`, `WORKER_MEM_LIMIT`, `WEB_MEM_LIMIT`) and capped logs without
query strings.

### Optional settings

These go in `.env`. Nothing here is required. Apply a change with `docker compose up -d` (a plain `restart` does not
read `.env` again).

| Setting | Default | What it does |
|---|---|---|
| `TRUSTED_PROXIES` | none | The reverse proxy whose headers are believed |
| `STAFF_ALLOWED_IPS` | everyone | Who may open the staff side |
| `COMPOSE_FILE` | `docker-compose.yml` | Adds optional parts, such as HTTPS below |

**Behind a reverse proxy: `TRUSTED_PROXIES`.** Every request reaches this server from the proxy. The proxy writes the
visitor's address in `X-Forwarded-For`, but anyone can send that header, so list the addresses the proxy connects
**from** (IP or CIDR range, comma separated):

```bash
TRUSTED_PROXIES=10.0.0.5
```

- The logs, sign-in limits, bans and `STAFF_ALLOWED_IPS` then use the visitor's address.
- HTTPS is recognised from the proxy's `X-Forwarded-Proto`, so `BACKEND_PROXY_HOPS` and `BACKEND_FORWARDED_PROTO` are
  not needed. The proxy must set both headers; for nginx: `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`
  and `proxy_set_header X-Forwarded-Proto $scheme;`
- A mistake in the value is reported in `docker compose logs web` and the setting is not applied.

**Limiting the staff side: `STAFF_ALLOWED_IPS`.** The web server answers "403 Forbidden" on `/scp` and the staff API
(`/api/v1`) to every address that is not in the list:

```bash
STAFF_ALLOWED_IPS=10.20.30.0/24,192.0.2.15/32
```

- `/24` is a whole network (here 10.20.30.0 to 10.20.30.255); `/32`, or no ending, is one address. IPv6 works too.
- The public site and its API (`/api/v1/portal`) stay open. So does `/scp/app/assets/`, which the public pages use.
- The API for other programs (`/api`, with API keys) is not affected.
- **Behind a proxy, set `TRUSTED_PROXIES` first.** Otherwise every visitor has the proxy's address.
- A mistake in the list closes the staff side to everyone, and `docker compose logs web` says which entry is wrong.

**HTTPS between the reverse proxy and this server** (TLS 1.3). Put the certificate and key in `certs/`; for a
self-signed one, with your site's name:

```bash
mkdir -p certs && openssl req -x509 -newkey rsa:3072 -nodes -days 730 -keyout certs/server.key -out certs/server.crt -subj "/CN=helpdesk.example.com" -addext "subjectAltName=DNS:helpdesk.example.com"
```

The web server does not run as root, so the key must belong to its user:

```bash
sudo chown 101:101 certs/server.key && sudo chmod 400 certs/server.key
```

1. Add the file to `.env`: `COMPOSE_FILE=docker-compose.yml:docker-compose.tls.yml` (a migrated install:
   `docker-compose.yml:docker-compose.migrated.yml:docker-compose.tls.yml`), then `docker compose up -d`. Port 443
   (`TLS_PORT`) now serves HTTPS; the HTTP port keeps working.
2. Give the proxy a copy of `server.crt` (never the key) and have it connect over HTTPS and verify it. For nginx:
   `proxy_pass https://SERVER:443;` `proxy_ssl_protocols TLSv1.3;` `proxy_ssl_verify on;`
   `proxy_ssl_trusted_certificate /path/server.crt;` `proxy_ssl_name helpdesk.example.com;`
3. When the site works through the proxy, add `:docker-compose.tls-only.yml` at the end of `COMPOSE_FILE` and run
   `docker compose up -d`. The HTTP port is closed (Docker Compose 2.24.4 or later).

After renewing the certificate, run `docker compose up -d --force-recreate web`. `update.sh` keeps both files.

## Updating

In the clone:

```bash
./update.sh --check
```

```bash
./update.sh
```

`--check` changes nothing. Without it the script backs up the database, `.env` and the upload volumes (to
`~/osticket-backup-<date>`), runs `git pull`, builds the images while the site keeps running, upgrades the database if
needed, starts the containers and checks that the site answers. `--no-pull` keeps the code as it is.

A site that still runs the PHP web container is **switched to this stack** the first
time: the script adds `BACKEND_SECRET_KEY` and `BACKEND_ALLOWED_HOSTS` to `.env`. Before you run it:

- the sign-in needs **HTTPS** (or a `localhost` address); for a plain-HTTP help desk address the script stops;
- take note of what it prints at the end: the new single sign-on callback address, and PHP plugins to install again.
  Two-factor sign-in is off until an agent turns it on under My Profile (to require it: Admin Panel > Settings > Agents).

The switch also installs the new versions of the Turnstile, audit and project head sync plugins that
were in use, with their settings. Check them under **Admin Panel > Plugins** afterwards; the project head e-mail is the
plugin's own text, not the old activity notice template. The password policy plugin is not needed: the rules (12 characters
and more) are built in.

`RESTORE.txt` in the backup folder says how to go back.

A site installed directly on a server (no Docker) moves with `migrate-to-docker.sh` (below).

## Plugins

PHP plugins do not run here. The new versions are in [`backend/plugins`](backend/plugins): download the `.zip` you need
(on GitHub: open the file, then **Download raw file**), upload it under **Admin Panel > Plugins**, confirm with your
password, add an instance, fill in its settings and enable it. Which is which: [backend/README.md](backend/README.md#plugins).
`turnstile` and `recaptcha` do the same job, so enable only one. Single sign-on, LDAP and two-factor sign-in are built in.

## Moving a server install to Docker

`migrate-to-docker.sh` builds a Docker copy of your running non-Docker site next to it, checks that the copy
matches, and prints a copy-paste cutover and rollback checklist. The old site keeps running and nothing is
switched over automatically. Run it as root on the server, from a `git pull`ed clone of this repository:

```bash
sudo ./migrate-to-docker.sh --check /var/www/osTicket     # report (the default); read-only apart from asking whether to install a missing Docker
sudo ./migrate-to-docker.sh --start                       # backup, build, import, verify
sudo ./migrate-to-docker.sh --final-sync                  # freeze the old site, copy the latest data, verify, print the checklist
sudo ./migrate-to-docker.sh --cutover                     # stop the old web server; Docker answers on the port it used
sudo ./migrate-to-docker.sh --rollback                    # undo --cutover
sudo ./migrate-to-docker.sh --unfreeze                    # put the old site back online after a --final-sync
sudo ./migrate-to-docker.sh --cleanup                     # remove the Docker copy (never the backups)
```

- **Needs:** Docker with the Compose plugin (if it is missing, `--check` and `--start` ask whether to install it from Docker's official repository on Debian/Ubuntu and RHEL/Fedora), the `mysql`/`mysqldump` client, and free disk for the backup. The old site may be an older version: the database of the copy is upgraded, the old one is not touched.
- **Result:** this stack, without PHP (`docker-compose.yml` with `docker-compose.migrated.yml`).
- **Backup first:** database dump, the whole web root and `ost-config.php` go to `~/osticket-migrate-<date>` (mode `0700`). Backups are never deleted.
- **Keeps** `SECRET_SALT` and the table prefix. New random passwords and keys go into `.env` (mode `0600`, not shown; it also sets the compose files and project name, so plain `docker compose` commands and `./update.sh` work in this folder). Attachments (also those the file-system plugin kept on disk), uploaded images and language packs are carried over.
- **Safe by default:** the copy listens on `127.0.0.1` only (look at it through an SSH tunnel), **sends and fetches no mail** and starts no background workers. An existing Docker setup is not touched.
- **Verification:** row counts (tickets, threads, entries, users, staff, organizations, files, attachments, tasks, config) and attachment files before the upgrade, then the sign-in page, security headers, the backend log and published ports. Any difference means "do not cut over" and a non-zero exit code.
- **`--final-sync`** puts the old site offline for end users (`isonline=0`), dumps again, re-imports, re-copies the files and verifies again. `--unfreeze` restores the previous setting.
- **HTTPS:** the new sign-in works only over HTTPS. If a proxy on another machine ends HTTPS, use `--cutover`. If the web server on this machine does, keep it and make it a reverse proxy to the copy (the checklist prints the lines for `.env`). For a plain-HTTP help desk address `--cutover` refuses.
- **`--cutover`** finds the web server (Apache/nginx) that answers for the old site, asks you to type `CUTOVER`, stops and disables it, publishes the Docker site on the same port and address, and starts the workers and mail. If the Docker site does not answer, the old server is started again. `--rollback` reverses it. While the Docker site is live, `--final-sync` and `--cleanup` refuse.
- **Updating afterwards:** `./update.sh`.
- If a run stops half-way, `--cleanup` and start again; the old install is only ever changed by `--final-sync`.

**Known limitations: you move these yourself:** the reverse proxy / virtual host and TLS, cron jobs (remove them; the workers replace them), mail piping (set up IMAP or POP instead), the single sign-on provider's callback addresses (printed at the cutover), PHP `.phar` plugins (install the new versions), attachments kept by an S3 plugin (they stay in S3; set up the new `storage-s3` plugin), monitoring and backups. Not supported: MariaDB-only collations (`uca1400`).

## What is in the repository

- `docker-compose.yml`: database, backend, the background workers (mail, webhooks, overdue tickets, clean-up) and the web server.
- `backend/`: the Django backend; its plugins are in `backend/plugins/` and its languages in `backend/locale/`.
- `frontend/`: the React screens. `Dockerfile.web` builds them into the web server's image.
- `static/`: the images and styles the web server serves.

## Update notice

Administrators are told when GitHub has a newer release of this build than `fork-version.txt` (notify only; nothing is
installed). Switch it off under Settings → System → Updates. The `Release` GitHub Action makes a release when that file
changes on `v2` or `main`.

## Translations

The texts of the screens and the server are written in English in the code; a language is `backend/locale/<code>/` (see
`backend/README.md`). Greek is the one every text must have. No rebuild of anything is needed to check or edit it.

- `dev/i18n.py check`: texts without Greek, or with different `%s` placeholders
- `dev/i18n.py update`: adds the missing ones to `backend/locale/el/LC_MESSAGES/django.po`; fill in each `msgstr`
- `dev/i18n.py status`: how much of each language is translated

### Translation check before every push

A git hook (`.githooks/pre-push`) runs `dev/i18n.py check` and cancels the push if a text has no Greek translation. It
needs only Python. On a fresh clone enable it once with `git config core.hooksPath .githooks`. In an emergency,
`git push --no-verify` skips it.

## License

This repository includes files of osTicket and is subject to its license. See `LICENSE`.
