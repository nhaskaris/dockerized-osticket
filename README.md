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

Then open `http://<host>/setup/` to run the database upgrader if the site shows
"offline", and remove `setup/` afterwards. Back up the database first
(`docker compose exec db sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' > backup.sql`).

Files uploaded through **Custom Assets** are written to `images/` inside the
container and are not on a volume, so they are lost when the container is
recreated; keep a copy in `osTicket/upload/images/` and rebuild.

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
