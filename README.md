dockerized-osticket
====================

**Contents**
- **Purpose:** Run osTicket inside containers using the provided `Dockerfile` and `docker-compose.yml`.
- **Stack:** PHP + Apache (containerized), MySQL/MariaDB (compose).

**Quick Start**

### Docker Installation

- **Prerequisites:** Docker and Docker Compose (v2) installed.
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

### Updating an existing Docker install

Rebuild to pick up code, PHP and hardening changes (security headers, hidden
version numbers, PHP session settings are all baked into the image):

```bash
git pull
docker compose up -d --build
```

No database or `.env` changes are needed for the hardening update itself.

**The web container no longer receives the whole `.env`** (it holds the database root password): `docker-compose.yml`
names the settings it gets. If you added your own variables to `.env` for the web container, list them there too.

**Installs moved with `migrate-to-docker.sh`** keep their own compose file, which `git pull` does not change. Run this
once in the clone (the old file is kept as `docker-compose.migrate.yml.bak`):

```bash
sed -i.bak '/^  web:/,/^    volumes:/{/^    env_file: \.env$/d; s/^      - TZ=\${TZ}$/&\n      - OST_DB_HOST=${OST_DB_HOST:-}\n      - OST_DB_NAME=${OST_DB_NAME:-}\n      - OST_DB_USER=${OST_DB_USER:-}\n      - OST_DB_PASS=${OST_DB_PASS:-}\n      - OST_DB_PREFIX=${OST_DB_PREFIX:-}\n      - OST_DISABLE_CRON=${OST_DISABLE_CRON:-}\n      - WEB_PORT=${WEB_PORT:-}/}' docker-compose.migrate.yml
docker compose up -d
```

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

**Installs moved with `migrate-to-docker.sh`** have their own compose file, and their web container is
`osticket-migrated-web-1` (use that name in both `docker cp` commands). Before `docker compose up`, add the volume to it, once:

```bash
sed -i -e 's#^\( *\)- osticket_attachments:/var/www/html/attachments$#&\n\1- osticket_images:/var/www/html/images#' -e '$a\  osticket_images:' docker-compose.migrate.yml
```

**Database version.** The database image is MySQL 8.4 (long-term support; MySQL 8.0 no longer gets security fixes).
An install that still runs 8.0 is upgraded in place by `git pull && docker compose up -d --build`: the server converts
its tables on first start, which takes a few seconds, and there is no way back to 8.0 afterwards. Take a dump first:

```bash
docker compose exec db sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --databases osticket' > osticket-backup.sql
```

The compose file passes `--mysql-native-password=ON`, because the existing database users log in that way and 8.4
switches it off by default.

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

The script prompts for the web root directory. Press Enter to use the default
`/var/www/html`, or enter the path to an existing osTicket web root.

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

- **Needs:** the same osTicket version as this repository (otherwise update first with `manual-update.sh`; a move and an upgrade must not happen together), Docker with the Compose plugin (if it is missing, `--check` and `--start` ask whether to install it from Docker's official repository on Debian/Ubuntu and RHEL/Fedora), the `mysql`/`mysqldump` client, and free disk for the backup.
- **Backup first:** database dump, the whole web root and `ost-config.php` go to `~/osticket-migrate-<date>` (mode `0700`). Backups are never deleted.
- **Keeps** `SECRET_SALT` and the table prefix. New random database passwords go into `.env` (mode `0600`, not shown; it also sets the compose file and project name, so plain `docker compose` commands work in this folder). The old site's images, extra plugin files and language packs are copied into this clone's git-ignored folders (`osTicket/upload/images`, `include/plugins`, `include/i18n`) and baked into the image. Attachments (database-stored ones are counted, folder copies are compared by file count and size), images, extra plugin files and language packs are carried over.
- **Safe by default:** the copy listens on `127.0.0.1` only (look at it through an SSH tunnel) and starts **without the cron daemon**. It uses its own compose file (`docker-compose.migrate.yml`), so an existing Docker setup is not touched.
- **Verification:** version, row counts (tickets, threads, entries, users, staff, organizations, files, attachments, tasks, config), schema signature, attachment files, login page, security headers, PHP errors, published ports. Any difference means "do not cut over" and a non-zero exit code.
- **`--final-sync`** puts the old site offline for end users (`isonline=0`), dumps again, re-imports, re-copies attachments and verifies again. `--unfreeze` restores the previous setting.
- **`--cutover`** finds the web server (Apache/nginx) that answers for the old site and the port and address it listens on, asks you to type `CUTOVER`, stops and disables it, and publishes the Docker site on that same port and address, then turns cron on. Proxies (local or on another machine), DNS and the public address stay as they are. If the Docker site does not answer, the old server is started again automatically. It refuses when this machine's web server also serves HTTPS for the site (Docker speaks plain HTTP: put a TLS proxy in front first) or when it cannot tell which port is the site's (`--listen-port N`). `--rollback` reverses it. While the Docker site is live, `--final-sync` and `--cleanup` refuse.
- **Updating afterwards** works like any Docker install: `git pull && docker compose up -d --build` in this folder.
- If a run stops half-way, `--cleanup` and start again; the old install is only ever changed by `--final-sync`.

**Known limitations: you move these yourself** (the check lists what it finds): the reverse proxy / virtual host and TLS, cron jobs and mail piping (the old ones keep running on the old site), the SSO provider's redirect URIs (the Keycloak/OAuth2 plugin settings are in the database and are copied), the server's own `php.ini`, monitoring and backups. Mail fetching and alerts are still switched on inside the copy (it has the same settings as the old site), so look at it but do not work in it. Not supported (the check refuses): an active storage plugin other than the file-system one, MariaDB-only collations (`uca1400`).

**Contributing**

- Fork, create a feature branch, and open a pull request with a clear description of changes.

**License**

- This repository includes osTicket code and is subject to the upstream license. See the top-level `LICENSE` file for repository licensing.

