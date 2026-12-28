dockerized-osticket
====================

**Contents**
- **Purpose:** Run osTicket inside containers using the provided `Dockerfile` and `docker-compose.yml`.
- **Stack:** PHP + Apache (containerized), MySQL/MariaDB (compose).

**Quick Start**

### Docker Installation

- **Prerequisites:** Docker and Docker Compose (v2) installed.
- **Set the passwords** (new installs only). This copies the template and fills in random ones, then shows the
  administrator's sign-in. A new install does not start with empty or default passwords.

```bash
cp .env.template .env && chmod 600 .env && db=$(openssl rand -hex 16) && sed -i.bak -e "s/^OST_DB_PASS=$/OST_DB_PASS=$db/" -e "s/^MYSQL_PASSWORD=$/MYSQL_PASSWORD=$db/" -e "s/^MYSQL_ROOT_PASSWORD=$/MYSQL_ROOT_PASSWORD=$(openssl rand -hex 16)/" -e "s/^OST_PASSWD=$/OST_PASSWD=$(openssl rand -hex 12)/" .env && rm .env.bak && grep -E '^OST_(USERNAME|PASSWD)=' .env
```

- **Who can reach it:** a new `.env` has `WEB_BIND=127.0.0.1`, so the site answers only on the server itself. Before
  others use it, set `WEB_BIND` to the address your proxy connects to, or `0.0.0.0` for every address.

- **Build & run:**

```bash
docker compose up -d --build
```

- **Follow logs:**

```bash
docker compose logs -f
```

- **Stop + remove containers:**

```bash
docker compose down
```

### Optional settings

These go in `.env`. Nothing here is required, and a line that is missing keeps the default. Apply a change with
`docker compose up -d` (a plain `restart` does not read `.env` again).

| Setting | Default | What it does |
|---|---|---|
| `WEB_BIND` | every address (a new `.env` has `127.0.0.1`) | The one address of the server the site listens on |
| `WEB_PORT` | `8080` in the template | The port of the site |
| `TRUSTED_PROXIES` | none | The reverse proxy whose headers are believed |
| `STAFF_ALLOWED_IPS` | everyone | Who may open the staff side, `/scp` |
| `WEB_MEM_LIMIT`, `DB_MEM_LIMIT` | `2g`, `1536m` | The most memory each container may use |
| `WEB_PIDS_LIMIT`, `DB_PIDS_LIMIT` | `300`, `300` | The most processes each container may run |
| `OST_DISABLE_CRON` | off | `1` stops the scheduled tasks: no mail fetching, no overdue checks |
| `COMPOSE_FILE` | `docker-compose.yml` | Adds optional parts, see below |

**Behind a reverse proxy: `TRUSTED_PROXIES`.** Every request reaches this server from the proxy, so without this setting
all visitors appear to have the proxy's address. The proxy writes the real address in the `X-Forwarded-For` header, but
anyone can send that header, so it is believed only when the request comes from an address listed here:

```bash
TRUSTED_PROXIES=10.0.0.5
```

- Use the address the proxy connects **from** (IP or CIDR range, comma separated for more than one).
- The logs, failed sign-ins, bans and `STAFF_ALLOWED_IPS` then use the visitor's address, and HTTPS is recognised, so
  cookies are marked secure.
- The proxy must add the visitor to `X-Forwarded-For` and set `X-Forwarded-Proto` itself, replacing what the visitor
  sent. For nginx: `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;` and
  `proxy_set_header X-Forwarded-Proto $scheme;`
- A mistake in the value is reported in `docker compose logs web` and the setting is not applied.
- Removing the line later does not clear the value from `ost-config.php`; edit it there too.

**Limiting the staff side: `STAFF_ALLOWED_IPS`.** Apache answers "403 Forbidden" on `/scp` to every address that is not
in the list, before osTicket runs:

```bash
STAFF_ALLOWED_IPS=10.20.30.0/24,192.0.2.15/32
```

- `/24` is a whole network (here 10.20.30.0 to 10.20.30.255); `/32`, or no ending, is one address. IPv6 works too.
- The public site stays open to everyone. So does `/scp/app/`, which holds only scripts and styles the public pages use.
- **Behind a proxy, set `TRUSTED_PROXIES` first.** Otherwise every visitor has the proxy's address: all of them are
  refused, or all of them get in if the proxy is in the list.
- It covers `/scp` only. The API (`/api`) has its own keys, each tied to an address.
- A mistake in the list closes `/scp` to everyone, and `docker compose logs web` says which entry is wrong.
- Locked out? Correct or remove the line on the server and run `docker compose up -d`.

**Optional parts: `COMPOSE_FILE`.** The files are separated by `:` and the main one comes first. An install moved with
`migrate-to-docker.sh` starts with `docker-compose.migrate.yml` instead.

| File to add | What it does | Its settings |
|---|---|---|
| `docker-compose.db-port.yml` | Publishes the database, for a tool that connects from the server | `DB_BIND` (`127.0.0.1`), `DB_PORT` (`3306`) |
| `docker-compose.tls.yml` | HTTPS between the proxy and this server (steps further down) | `TLS_BIND` (every address), `TLS_PORT` (`443`) |
| `docker-compose.tls-only.yml` | Closes the HTTP port once HTTPS works; goes last | |

```bash
COMPOSE_FILE=docker-compose.yml:docker-compose.tls.yml
```

### Updating an existing Docker install

Rebuild to pick up code, PHP and hardening changes (security headers, hidden
version numbers, PHP session settings are all baked into the image):

```bash
git pull
docker compose up -d --build
```

No database or `.env` changes are needed for the hardening update itself.

**Scheduled tasks.** The web container runs `api/cron.php` every 5 minutes (mail fetching, overdue tickets, clean-up,
webhook retries). Remove any cron job on the server that did this for the container, so mail is not fetched twice.

**Database version.** The database image is MySQL 8.4 (long-term support; MySQL 8.0 no longer gets security fixes).
An install that still runs 8.0 is upgraded in place by the same `git pull && docker compose up -d --build`: the
server converts its tables on first start, which takes a few seconds, and there is no way back to 8.0 afterwards.
Take a dump first:

```bash
docker compose exec db sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --databases osticket' > osticket-backup.sql
```

The compose file passes `--mysql-native-password=ON`, because the existing database users log in that way and 8.4
switches it off by default.

**The web container no longer receives the whole `.env`** (it holds the database root password): `docker-compose.yml`
names the settings it gets. If you added your own variables to `.env` for the web container, list them there too.

**Network, logs and passwords.**

- The database is no longer published on the server: only the web container reaches it, on an internal network. For a
  tool or backup job that connects from the server itself, add `docker-compose.db-port.yml`:
  `docker compose -f docker-compose.yml -f docker-compose.db-port.yml up -d` (or set
  `COMPOSE_FILE=docker-compose.yml:docker-compose.db-port.yml` in `.env`). `docker compose exec db ...` needs nothing.
- Apache logs the path without its query string, and no Referer, so login codes and tokens stay out of the logs.
- Container logs are kept up to 5 files of 10 MB.
- Both containers are read-only: they can write only to their volumes and to in-memory `/tmp` and `/run`, so a flaw
  in the web app cannot change its code. To change a file in the image, rebuild it (`docker compose up -d --build`).
- PHP cannot run system commands and opens files only in the app, its config and `/tmp` (`php-docker.ini`).
- Both containers drop all Linux capabilities except the few their start-up needs.
- Each container has a memory and process limit, so one of them cannot take the whole server down.
- After the first install, delete `OST_PASSWD` from `.env`: only the installer needs them.

**HTTPS between the reverse proxy and this server** (optional, TLS 1.3). Put the certificate and key in `certs/`; for a
self-signed one, with your site's name:

```bash
mkdir -p certs && openssl req -x509 -newkey rsa:3072 -nodes -days 730 -keyout certs/server.key -out certs/server.crt -subj "/CN=helpdesk.example.com" -addext "subjectAltName=DNS:helpdesk.example.com"
chmod 600 certs/server.key
```

1. Add `docker-compose.tls.yml` to `.env`: `COMPOSE_FILE=docker-compose.yml:docker-compose.tls.yml` (a migrated install:
   `docker-compose.migrate.yml:docker-compose.tls.yml`), then `docker compose up -d`. Port 443 (`TLS_PORT`) now serves
   HTTPS; the HTTP port keeps working.
2. Give the proxy a copy of `server.crt` (never the key) and have it connect over HTTPS and verify it. For nginx:
   `proxy_pass https://SERVER:443;` `proxy_ssl_protocols TLSv1.3;` `proxy_ssl_verify on;`
   `proxy_ssl_trusted_certificate /path/server.crt;` `proxy_ssl_name helpdesk.example.com;`
3. When the site works through the proxy, add `:docker-compose.tls-only.yml` at the end of `COMPOSE_FILE` and run
   `docker compose up -d`. The HTTP port is closed (Docker Compose 2.24.4 or later).

After renewing the certificate, run `docker compose up -d --force-recreate web`.

**Installs moved with `migrate-to-docker.sh`** use `docker-compose.migrate.yml` (their `.env` names it), so the same
`git pull && docker compose up -d --build` updates them. Keep local changes in `.env` or in an extra file added to
`COMPOSE_FILE`: an older install has its own generated copy of the file, which the first pull replaces. If that copy
still says `mysql:8.0`, the database is upgraded to 8.4 on the next start, so take a dump first.

**Coming from the old layout** (code bind-mounted from `./osTicket/upload`, with
`ost-config.php` inside that folder)? The image now keeps the config in a Docker
volume. The container detects your existing database, skips the automatic
install (nothing is overwritten) and prints these steps in `docker compose logs web`.
Copy your config into the volume once:

```bash
docker compose build
docker compose run --rm -T --no-deps --entrypoint sh web -c \
  'cat > /var/osticket-config/ost-config.php && chown www-data:www-data /var/osticket-config/ost-config.php' \
  < osTicket/upload/include/ost-config.php
docker compose restart web
```

If the site shows "offline", sign in at `http://<host>/scp/` as an administrator to run
the database upgrader. Back up the database first
(`docker compose exec db sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' > backup.sql`).

Files uploaded through **Custom Assets** are written to `images/`, which is kept on the `osticket_images` volume, so they
survive a rebuild. **Updating from a version without that volume:** copy them out first, and back after the rebuild:

```bash
docker cp osticket-web:/var/www/html/images ./images-backup
git pull
docker compose up -d --build
docker cp ./images-backup/. osticket-web:/var/www/html/images/
docker compose restart web
```

**Installs moved with `migrate-to-docker.sh`** call their web container `osticket-migrated-web-1`: use that name in both
`docker cp` commands. Their compose file already has the volume.

### Manual Update (Non-Docker)

For upgrading an existing osTicket installation on a traditional LAMP/LEMP server:

1. **Make the script executable:**

```bash
chmod +x manual-update.sh
```

2. **Run the update script as root:**

```bash
sudo ./manual-update.sh
```

The script looks for your installation by itself: it searches the usual web folders
(`/var/www`, `/srv`, `/opt`, ...) and the document roots named in the Apache/nginx
configuration for a folder with `include/ost-config.php`, and never offers this repository's
own copy. With one match, press Enter to use it. With several, pick one by number. With none,
type the web root directory. You can also pass it directly: `sudo ./manual-update.sh /var/www/osTicket/upload`.

The script will:
- Backup your existing osTicket files (config, plugins, languages, attachments)
- Remove old installation files from `/var/www/html` (or your specified web root)
- Copy new osTicket files from `osTicket/upload/` (including `.htaccess`)
- Restore your backed-up configuration and data
- Install Apache hardening (`apache/zz-osticket-security.conf`, `mod_headers`) and merge the `php.ini` settings
- Set proper file permissions
- Clear cache

**Manual Installation Requirements:**
- PHP 8.2 or higher (8.3 and 8.5 are tested; 8.5 is what the Docker image uses). On PHP 8.4 and later the `imap` extension is no longer part of PHP and has to be installed separately. The script also refuses PHP branches past
  their security end-of-life and builds that are behind the latest patch release
  (distro packages are checked for pending `php*` updates instead, since they
  backport fixes). Override with `SKIP_PHP_CHECK=1` / `PHP_PATCH_CHECK=off`.
- MySQL 5.5+ or MariaDB 10.0+
- Apache or Nginx web server
- Existing osTicket installation (if upgrading)

**Project Structure (selected)**

- `docker-compose.yml`: Compose file to build and orchestrate containers.
- `Dockerfile`: Image build instructions for the PHP/Apache app container.
- `php.ini`: PHP configuration used by the container.
- `osTicket/`: Application source tree (official osTicket structure).
	- `osTicket/upload/`: Public webroot and PHP front-end files (index.php, login.php, tickets.php, etc.).
- `plugins/`: Optional plugins bundled with this repo (example: `recaptchav2/`).
- `languages/`

**PHAR Plugin Customization**

The `phar_customization/` scripts are used to extract and rebuild a PHAR
plugin, using `plugins/example.phar` as the default example:

1. **Extract the PHAR from the repository root:**

```bash
php phar_customization/extract.php \
	--phar plugins/example.phar \
	--output-dir phar_customization/example
```

The plugin files are extracted to `phar_customization/example/`. Edit the
extracted files as needed.

2. **Rebuild the PHAR from the customization directory:**

```bash
php -d phar.readonly=0 phar_customization/repack.php \
	--input-dir phar_customization/example \
	--output phar_customization/example.phar
```

3. **Back up the original and replace the plugin:**

```bash
cp plugins/example.phar plugins/example.phar.bak
mv phar_customization/example.phar plugins/example.phar
```

The PHP CLI must have the Phar extension
enabled. The `phar.readonly=0` option is required when creating the rebuilt
archive. Restart or rebuild the osTicket container after replacing the plugin.

**Configuration & Customization**

- To change PHP settings, edit `php.ini` before building the image.
- The `Dockerfile` pins the PHP patch release (`FROM php:8.5.x-apache-bookworm`). Bump it when a new
  patch ships (`manual-update.sh` flags an outdated PHP) and rebuild with `docker compose up -d --build`.
- Test ticket generation in the staff queue UI is disabled by default. To enable it, set `OST_ENABLE_TEST_TICKET_GENERATION=true` on the app container environment.

**Development Notes**

- For code changes in `osTicket/`, rebuild the container so the image picks up the changes (unless you mount the code at runtime):

```bash
docker compose up -d --build
```

- If using bind mounts for development, ensure file permissions are correct for the Apache/PHP user inside the container (commonly `www-data`).

**Contributing**

- Fork, create a feature branch, and open a pull request with a clear description of changes.

**License**

- This repository includes osTicket code and is subject to the upstream license. See the top-level `LICENSE` file for repository licensing.


### Moving a bare-metal install to Docker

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

- **Needs:** this fork at the same version as the repository (otherwise update first with `manual-update.sh`; a move and an upgrade must not happen together), Docker with the Compose plugin (if it is missing, `--check` and `--start` ask whether to install it from Docker's official repository on Debian/Ubuntu and RHEL/Fedora), the `mysql`/`mysqldump` client, and free disk for the backup.
- **Backup first:** database dump, the whole web root and `ost-config.php` go to `~/osticket-migrate-<date>` (mode `0700`). Backups are never deleted.
- **Keeps** `SECRET_SALT` and the table prefix. New random database passwords go into `.env` (mode `0600`, not shown; it also sets the compose file and project name, so plain `docker compose` commands work in this folder). The old site's images, extra plugin files and language packs are copied into this clone's git-ignored folders (`osTicket/upload/images`, `include/plugins`, `include/i18n`) and baked into the image. Attachments (database-stored ones are counted, folder copies are compared by file count and size), images, extra plugin files and language packs are carried over.
- **Safe by default:** the copy listens on `127.0.0.1` only (look at it through an SSH tunnel) and starts **without the cron daemon**. It uses its own compose file (`docker-compose.migrate.yml`), so an existing Docker setup is not touched.
- **Verification:** version, row counts (tickets, threads, entries, users, staff, organizations, files, attachments, tasks, config), schema signature, attachment files, login page, security headers, PHP errors, published ports. Any difference means "do not cut over" and a non-zero exit code.
- **`--final-sync`** puts the old site offline for end users (`isonline=0`), dumps again, re-imports, re-copies attachments and verifies again. `--unfreeze` restores the previous setting.
- **`--cutover`** finds the web server (Apache/nginx) that answers for the old site and the port and address it listens on, asks you to type `CUTOVER`, stops and disables it, and publishes the Docker site on that same port and address, then turns cron on. Proxies (local or on another machine), DNS and the public address stay as they are. If the Docker site does not answer, the old server is started again automatically. It refuses when this machine's web server also serves HTTPS for the site (Docker speaks plain HTTP: put a TLS proxy in front first) or when it cannot tell which port is the site's (`--listen-port N`). `--rollback` reverses it. While the Docker site is live, `--final-sync` and `--cleanup` refuse.
- **Updating afterwards** works like any Docker install: `git pull && docker compose up -d --build` in this folder.
- If a run stops half-way, `--cleanup` and start again; the old install is only ever changed by `--final-sync`.

**Known limitations: you move these yourself** (the check lists what it finds): the reverse proxy / virtual host and TLS, cron jobs and mail piping (the old ones keep running on the old site), the SSO provider's redirect URIs (the Keycloak/OAuth2 plugin settings are in the database and are copied), the server's own `php.ini`, monitoring and backups. Mail fetching and alerts are still switched on inside the copy (it has the same settings as the old site), so look at it but do not work in it. Not supported (the check refuses): stock osTicket without this fork, an active storage plugin other than the file-system one, MariaDB-only collations (`uca1400`).

## Update notice

Administrators see a "new version available" pop-up when GitHub has a newer release of this build than `osTicket/upload/include/fork-version.txt` (notify only; nothing is installed). Switch it off under Settings → System → Updates. **To ship a release:** change the number in `fork-version.txt` (e.g. `2.1.0`), commit and push to `v2`. The `Release` GitHub Action then publishes release `v2.1.0` with notes generated from the commits and a zip of `osTicket/upload` attached (see `.github/workflows/release.yml`). Use a version like `2.1.0-beta.1` for a pre-release, which the update notice ignores.

Test it locally with the Docker stack: `dev/update-test.sh newer|same|broken|reset`, then press "Check now" in Settings → System.

## Translations (Greek)

The pages this fork adds (status page, Issues, dashboard analytics, Appearance, update notice) are translated into Greek in `languages/custom/el.json` (English text → Greek text). `manual-update.sh` refreshes language packs from `languages/`: every language already installed on the site is replaced by the repo's copy (unless the installed pack is newer). A language that is not installed is never added, Greek included. Apache is restarted afterwards, which also clears PHP's cache of the old pack.

- Check for texts without a translation: `dev/i18n.sh check` (run it before a release)
- After editing `el.json`: `dev/i18n.sh build` merges it into `languages/el.phar`; `dev/i18n.sh install` also copies it into the local Docker site (then run `docker exec osticket-web apachectl graceful`)
- A new page's file must be added to the `FILES` list in `dev/i18n.py` so its texts are checked.
- English needs nothing: the English wording is the source text.

### Translation check before every push

A git hook (`.githooks/pre-push`) runs `dev/i18n.py check` and cancels the push if any text has no Greek translation or `languages/el.phar` is out of date. It needs the Docker stack running. On a fresh clone enable it once with `git config core.hooksPath .githooks`. In an emergency, `git push --no-verify` skips it.
