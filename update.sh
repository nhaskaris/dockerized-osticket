#!/bin/bash
###########################################################################
# osTicket: update a Docker install
#
#   ./update.sh               backup, git pull, build, upgrade the database, start, check
#   ./update.sh --no-pull     the same with the code as it is now
#   ./update.sh --check       say what would happen; changes nothing
#
# A site that still runs the PHP web container is switched to this stack (docker-compose.yml).
# Options: --backup-dir DIR, --yes (do not ask), --help
###########################################################################
set -uo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BOLD='\033[1m'; NC='\033[0m'
ok()    { echo -e "  ${GREEN}✓${NC} $*"; }
warn()  { echo -e "  ${YELLOW}⚠${NC} $*"; }
head1() { echo ""; echo -e "${BOLD}$*${NC}"; }
die()   { echo -e "${RED}Error: $*${NC}" >&2; exit 1; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO" || exit 1
ENV_FILE="$REPO/.env"
. "$REPO/docker/scripts-common.sh"

PULL=1; CHECK=0; ASSUME_YES=0; BACKUP_DIR=""; ARGS=("$@")
while [ $# -gt 0 ]; do
    case "$1" in
        --no-pull) PULL=0 ;;
        --check) CHECK=1; PULL=0 ;;
        --backup-dir) BACKUP_DIR="${2:-}"; shift ;;
        --yes|-y) ASSUME_YES=1 ;;
        --help|-h) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) die "Unknown option $1 (try --help)" ;;
    esac
    shift
done

docker compose version >/dev/null 2>&1 && docker info >/dev/null 2>&1 || die "Docker with the Compose plugin is needed (and permission to use it: try sudo)."
[ -f "$ENV_FILE" ] || die "No .env here: this folder is not a Docker install. A site without Docker moves with ./migrate-to-docker.sh."
command -v openssl >/dev/null 2>&1 || die "openssl is required"

# ----------------------------------------------------- what runs here ----
SWITCH=0; LIVE=1; COMPOSE_WANTED="docker-compose.yml"
MIGRATED="docker-compose.yml:docker-compose.migrated.yml"
# the optional HTTPS files stay on top of the list
CURRENT=$(env_get COMPOSE_FILE); TLS=""
case "$CURRENT" in *:docker-compose.tls.yml*) TLS=":docker-compose.tls.yml${CURRENT#*:docker-compose.tls.yml}"; CURRENT=${CURRENT%%:docker-compose.tls.yml*} ;; esac
case "$CURRENT" in
    ""|docker-compose.yml|docker-compose.django.yml) ;;
    docker-compose.yml:docker-compose.backend.yml) SWITCH=1 ;;
    "$MIGRATED"|docker-compose.django.yml:docker-compose.migrated.yml)
        COMPOSE_WANTED=$MIGRATED; [ "$(env_get COMPOSE_PROFILES)" = live ] || LIVE=0 ;;
    docker-compose.migrate.yml)
        SWITCH=1; COMPOSE_WANTED=$MIGRATED; [ "$(env_get OST_DISABLE_CRON)" = 1 ] && LIVE=0 ;;
    *) die "COMPOSE_FILE in .env is '$(env_get COMPOSE_FILE)', which this script does not know. Update it by hand (backend/README.md)." ;;
esac
COMPOSE_WANTED="$COMPOSE_WANTED$TLS"

FILES=(); IFS=: read -r -a names <<< "$COMPOSE_WANTED"; for f in "${names[@]}"; do FILES+=(-f "$REPO/$f"); done
dc() { docker compose --progress quiet --project-directory "$REPO" --env-file "$ENV_FILE" "${FILES[@]}" "$@"; }
sql() { dc exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -B "$MYSQL_DATABASE" -e "$0"' "$1" 2>/dev/null; }

# compose needs the key to read the file at all
[ -n "$(env_get BACKEND_SECRET_KEY)" ] && NEW_KEY="" || NEW_KEY=$(rand 50)
export BACKEND_SECRET_KEY="${NEW_KEY:-$(env_get BACKEND_SECRET_KEY)}"

PROJECT=$(dc config 2>/dev/null | sed -n 's/^name: //p')
[ -n "$PROJECT" ] || { dc config >/dev/null; die "Docker Compose cannot read the settings (see above)."; }

# A site started with another project name (docker compose -p) has its data under that name, not the folder's.
db_projects() {
    docker ps "$@" --filter "label=com.docker.compose.project.working_dir=$REPO" --filter label=com.docker.compose.service=db \
        --format '{{.Label "com.docker.compose.project"}}' | sort -u
}
PIN=""
RUNS_AS=$(db_projects); [ -n "$RUNS_AS" ] || RUNS_AS=$(db_projects -a)
if [ -n "$RUNS_AS" ] && ! grep -qx "$PROJECT" <<< "$RUNS_AS"; then
    [ "$(wc -l <<< "$RUNS_AS")" -eq 1 ] && [ -z "$(env_get COMPOSE_PROJECT_NAME)${COMPOSE_PROJECT_NAME:-}" ] \
        || die "The containers of this folder run as project $(echo $RUNS_AS), but the settings say $PROJECT.
Set COMPOSE_PROJECT_NAME in .env to the one that holds your data and run this again. Nothing was changed."
    PIN=$RUNS_AS; PROJECT=$PIN; export COMPOSE_PROJECT_NAME=$PIN
fi
docker volume inspect "${PROJECT}_db_data" >/dev/null 2>&1 || die "No database volume '${PROJECT}_db_data': there is no site here to update. First install: backend/README.md."

# The PHP web container listens on 80, ours on 8080; without one, only this stack has the volume of the built screens.
on_php() {
    local web; web=$(docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" --filter label=com.docker.compose.service=web | head -1)
    if [ -n "$web" ]; then docker inspect -f '{{json .Config.ExposedPorts}}' "$web" | grep -q '"80/tcp"'
    else ! docker volume inspect "${PROJECT}_osticket_app_web" >/dev/null 2>&1; fi
}
on_php && SWITCH=1
wait_db() {
    local i
    for i in $(seq 1 60); do sql "SELECT 1" >/dev/null && return 0; sleep 2; done
    return 1
}
PREFIX=$(env_get OST_DB_PREFIX); PREFIX=${PREFIX:-ost_}
dc ps --status running --services 2>/dev/null | grep -qx db || { [ "$CHECK" = 1 ] && die "The database container is not running."; dc up -d db >/dev/null || die "Cannot start the database."; }
wait_db || die "The database does not answer. See: docker compose logs db"
URL=$(sql "SELECT value FROM ${PREFIX}config WHERE namespace='core' AND \`key\`='helpdesk_url'")

head1 "This install"
ok "Project $PROJECT, address ${URL:-unknown}"
[ -z "$PIN" ] || warn "The site was started under this project name, not the folder's: it is kept, as COMPOSE_PROJECT_NAME in .env."
[ "$SWITCH" = 1 ] && ok "Still on PHP: it will be switched to the Django stack" || ok "Already on the Django stack"
HOST=$(host_of "$URL")
if [ -n "$HOST" ] && ! is_local_host "$HOST" && [[ "$URL" != https://* ]] && [ "$(env_get BACKEND_FORWARDED_PROTO)" != https ]; then
    die "The help desk address is plain HTTP ($URL). Sign-in on the new stack works only over HTTPS.
Put HTTPS in front (a reverse proxy with a certificate), then set the address to https:// under Admin Panel > Settings > System
and run this again. Nothing was changed."
fi
[ "$CHECK" = 1 ] && { echo ""; echo "Nothing was changed. Run without --check to update."; exit 0; }

if [ "$ASSUME_YES" -ne 1 ]; then
    echo ""
    echo "  The site is backed up, rebuilt and restarted; it is unreachable for a minute or two."
    read -r -p "  Continue? [y/N] " a; [[ "$a" =~ ^[Yy]$ ]] || { echo "Stopped. Nothing was changed."; exit 0; }
fi

# ---------------------------------------------------------------- code ----
OLD_REV=$(git rev-parse --short HEAD 2>/dev/null || echo "")
if [ "$PULL" = 1 ]; then
    head1 "Getting the latest code"
    before=$(cat "$0" "$REPO/docker/scripts-common.sh" | openssl dgst -sha256)
    git pull --ff-only || die "git pull failed (see above). Sort it out, or run with --no-pull."
    if [ "$before" != "$(cat "$0" "$REPO/docker/scripts-common.sh" | openssl dgst -sha256)" ]; then
        [ -z "$PIN" ] || unset COMPOSE_PROJECT_NAME
        exec "$0" ${ARGS[@]+"${ARGS[@]}"} --no-pull --yes
    fi
fi

readable_sources || die "Cannot make the code readable for the containers (see above). Nothing was changed."

# -------------------------------------------------------------- backup ----
BACKUP_DIR=${BACKUP_DIR:-$HOME/osticket-backup-$(date +%Y%m%d_%H%M%S)}
( umask 077; mkdir -p "$BACKUP_DIR" ) || die "Cannot create $BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
cp "$ENV_FILE" "$BACKUP_DIR/env"; chmod 600 "$BACKUP_DIR/env"
# also in the copy, so that going back finds the same volumes
[ -z "$PIN" ] || printf '\nCOMPOSE_PROJECT_NAME=%s\n' "$PIN" >> "$BACKUP_DIR/env"

# ------------------------------------------------------------- settings ----
[ -z "$PIN" ] || env_set COMPOSE_PROJECT_NAME "$PIN"
[ -n "$NEW_KEY" ] && env_set BACKEND_SECRET_KEY "$NEW_KEY"
[ -n "$(env_get BACKEND_ALLOWED_HOSTS)" ] || env_set BACKEND_ALLOWED_HOSTS "$(allowed_hosts "$URL")"
if [ "$SWITCH" = 1 ]; then
    # the PHP container spoke plain HTTP, so an https:// address means a proxy in front of it
    if [[ "$URL" == https://* ]] && ! is_local_host "$HOST" && [ -z "$(env_get BACKEND_FORWARDED_PROTO)" ]; then
        env_set BACKEND_FORWARDED_PROTO https; env_set BACKEND_PROXY_HOPS 2
    fi
    if [ "$COMPOSE_WANTED" != docker-compose.yml ]; then
        [ -n "$(env_get WEB_BIND)" ] || env_set WEB_BIND 127.0.0.1
        [ "$LIVE" = 1 ] && env_set COMPOSE_PROFILES live || env_set BACKEND_MAIL_ENABLED 0
    fi
fi

head1 "Building the images (the site keeps running)"
dc build -q >/dev/null || { cp "$BACKUP_DIR/env" "$ENV_FILE"; die "Building failed (see above). The site is unchanged."; }
ok "Built"
IMAGE=osticket-backend; [ "$COMPOSE_WANTED" != docker-compose.yml ] && IMAGE=osticket-migrated-backend

head1 "Backup → $BACKUP_DIR"
( umask 077; dc exec -T db sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers --no-tablespaces "$MYSQL_DATABASE"' 2>/dev/null | gzip > "$BACKUP_DIR/database.sql.gz" ) \
    && gzip -dc "$BACKUP_DIR/database.sql.gz" | tail -c 300 | grep -q "Dump completed" || { cp "$BACKUP_DIR/env" "$ENV_FILE"; die "The database backup failed. The site is unchanged."; }
ok "Database"
for v in osticket_config osticket_attachments osticket_images osticket_plugins; do
    docker volume inspect "${PROJECT}_$v" >/dev/null 2>&1 || continue
    ( umask 077; docker run --rm --network none --user 0 -v "${PROJECT}_$v:/v:ro" --entrypoint tar "$IMAGE" -C /v -czf - . > "$BACKUP_DIR/$v.tar.gz" ) \
        || { cp "$BACKUP_DIR/env" "$ENV_FILE"; die "Backing up $v failed. The site is unchanged."; }
    ok "$v"
done
# The PHP stack has no update.sh, so this code was fetched by hand first: going back needs the last commit that had PHP.
if [ "$SWITCH" = 1 ] && ! git cat-file -e HEAD:osTicket/upload/main.inc.php 2>/dev/null; then
    OLD_REV=""
    for rev in $(git reflog -50 --format=%h 2>/dev/null); do
        git cat-file -e "$rev:osTicket/upload/main.inc.php" 2>/dev/null && { OLD_REV=$rev; break; }
    done
fi
cat > "$BACKUP_DIR/RESTORE.txt" <<TXT
To go back to what ran before this update, in $REPO:
  docker compose down --remove-orphans            (never add -v: that deletes the data)
  git checkout ${OLD_REV:-<the version you ran before>}
  cp "$BACKUP_DIR/env" .env
  docker compose up -d db                         (wait until it is up)
  gzip -dc "$BACKUP_DIR/database.sql.gz" | docker compose exec -T db sh -c 'mysql -uroot -p"\$MYSQL_ROOT_PASSWORD" "\$MYSQL_DATABASE"'
  docker compose up -d --build
TXT

# ------------------------------------------------------------ switch over ----
failed() { die "$1
The data is backed up. How to go back: $BACKUP_DIR/RESTORE.txt"; }
head1 "Updating"
dc stop web backend mail webhooks overdue housekeeping >/dev/null 2>&1
env_set COMPOSE_FILE "$COMPOSE_WANTED"
dc run --rm -T volumes-owner >/dev/null || failed "Could not hand the upload folders to the new backend."
dc run --rm -T --no-deps backend sh -c 'test -n "$OST_SECRET_SALT" || test -r /var/osticket-config/ost-config.php' \
    || failed "No SECRET_SALT: neither ost-config.php in the config volume nor OST_SECRET_SALT in .env."
dc run --rm -T --no-deps backend python manage.py upgrade --yes || failed "The database upgrade failed (see above)."
if [ "$(sql "SELECT COUNT(*) FROM ${PREFIX}file WHERE bk='F'")" != 0 ]; then
    install_folder_storage || failed "Attachments are kept in a folder and the storage plugin could not be installed."
fi
if [ "$SWITCH" = 1 ]; then
    dc run --rm -T --no-deps -v "$REPO/backend/plugins:/bundled:ro" backend python manage.py carry_plugins /bundled \
        || warn "The plugin settings could not be carried over: set the plugins up under Admin Panel > Plugins."
fi
dc up -d --remove-orphans >/dev/null || failed "Could not start the new containers."

head1 "Checking"
# asked inside the web container: the HTTP port may be closed to the server (docker-compose.tls-only.yml)
get() { dc exec -T web wget -q -O /dev/null --header "Host: localhost" "http://127.0.0.1:8080$1" 2>/dev/null; }
good=0
for i in $(seq 1 60); do
    get /api/v1/portal/session && get /scp/app/client.html && { good=1; break; }
    sleep 2
done
[ "$good" = 1 ] || failed "The site does not answer. See: docker compose logs backend web"
ok "The site answers"
[ "$LIVE" = 1 ] || warn "This copy has not been cut over: its background workers stay off."

if [ "$SWITCH" = 1 ]; then
    head1 "Switched to the Django stack. Still for you to do"
    switch_notes "$URL" "$PREFIX"
fi
echo ""
echo -e "${GREEN}${BOLD}Updated.${NC} Backup: $BACKUP_DIR (keep it until you have checked the site)."
