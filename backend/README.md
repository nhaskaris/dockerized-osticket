# osTicket backend (Django)

The new backend that will replace the PHP code behind the React screens, one area at a time. It reads and
writes the same MySQL 8.4 database osTicket uses. This folder is only the skeleton so far: health checks,
secure settings, tests and a hardened container. Nothing of the running site depends on it.

## Run it next to the site

Add to `.env`:

```
BACKEND_SECRET_KEY=<a long random string>     # python3 -c "import secrets;print(secrets.token_urlsafe(64))"
BACKEND_DB_USER=osticket_api
BACKEND_DB_PASSWORD=<a long random string>
```

Create the database user once (it gets only what it needs; widen it per feature, never use root):

```bash
docker compose exec db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "CREATE USER IF NOT EXISTS \"osticket_api\"@\"%\" IDENTIFIED BY \"<same password>\"; GRANT SELECT ON \`$MYSQL_DATABASE\`.* TO \"osticket_api\"@\"%\";"'
```

```bash
docker compose -f docker-compose.yml -f docker-compose.backend.yml up -d --build backend
curl http://127.0.0.1:8000/healthz     # {"status": "ok"}
curl http://127.0.0.1:8000/readyz      # {"status": "ok"} when the database answers
```

## Checks (also run by GitHub on every change and weekly)

```bash
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
ruff check . && bandit -q -r config core -c pyproject.toml
pip-audit -r requirements.txt --require-hashes --disable-pip
python -m pytest
```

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
