#!/bin/bash
###########################################################################
# osTicket: move an install that runs directly on a server (PHP, no Docker) into the Django Docker setup
#
# Run it as root, on the server that runs the bare-metal site, from the clone
# of this repository (git pull first). The old site keeps running the whole
# time; the Docker copy runs next to it on 127.0.0.1 only, without sending or
# fetching mail. Nothing is switched over until you run --cutover (and you
# confirm it). The new sign-in needs HTTPS: --cutover refuses without it.
#
#   ./migrate-to-docker.sh [--check] [WEB_ROOT]      report (default); read-only, except it asks first whether to install a missing Docker
#   ./migrate-to-docker.sh --start [WEB_ROOT]        backup, build, import, verify
#   ./migrate-to-docker.sh --final-sync              freeze the old site, copy the latest data, verify
#   ./migrate-to-docker.sh --cutover                 stop the old web server and let Docker answer on the port it used (same address, no proxy change)
#   ./migrate-to-docker.sh --rollback                undo --cutover: old web server back, Docker copy back on 127.0.0.1
#   ./migrate-to-docker.sh --unfreeze                put the old site back online (after --final-sync)
#   ./migrate-to-docker.sh --cleanup                 remove what this script created (never the backups)
#
# Options: --port N (port of the Docker copy, default: first free from 8081), --listen-port N (cutover: the old site's port),
#          --backup-dir DIR,
#          --yes (do not ask), --help
###########################################################################
set -uo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BOLD='\033[1m'; NC='\033[0m'
ok()   { echo -e "  ${GREEN}✓${NC} $*"; }
warn() { echo -e "  ${YELLOW}⚠${NC} $*"; WARNINGS=$((WARNINGS + 1)); }
bad()  { echo -e "  ${RED}✗${NC} $*"; PROBLEMS=$((PROBLEMS + 1)); }
info() { echo -e "    $*"; }
head1() { echo ""; echo -e "${BOLD}$*${NC}"; }
die()  { echo -e "${RED}Error: $*${NC}" >&2; exit 1; }
WARNINGS=0; PROBLEMS=0

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO" || exit 1
STATE="$REPO/.migrate-state"
COMPOSE_FILES="docker-compose.yml:docker-compose.migrated.yml"
ENV_FILE="$REPO/.env"
. "$REPO/docker/scripts-common.sh"
PROJECT="osticket-migrated"
CONTAINER_ATTACH="/var/www/html/attachments"
IMAGE="osticket-migrated-backend"

MODE="check"; WEB_ROOT=""; PORT=""; LISTEN_PORT=""; BACKUP_DIR=""; ASSUME_YES=0
while [ $# -gt 0 ]; do
    case "$1" in
        --check) MODE=check ;;
        --start) MODE=start ;;
        --final-sync) MODE=final ;;
        --cutover) MODE=cutover ;;
        --rollback) MODE=rollback ;;
        --unfreeze) MODE=unfreeze ;;
        --cleanup) MODE=cleanup ;;
        --port) PORT="${2:-}"; shift ;;
        --listen-port) LISTEN_PORT="${2:-}"; shift ;;
        --backup-dir) BACKUP_DIR="${2:-}"; shift ;;
        --yes|-y) ASSUME_YES=1 ;;
        --help|-h) sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        -*) die "Unknown option $1 (try --help)" ;;
        *) WEB_ROOT="$1" ;;
    esac
    shift
done

[ "$EUID" -eq 0 ] || die "Run this script as root (sudo)."
umask 077

confirm() {   # confirm "question"  → 0 for yes
    [ "$ASSUME_YES" -eq 1 ] && return 0
    local a; read -r -p "  $1 [y/N] " a
    [[ "$a" =~ ^[Yy]$ ]]
}

# ---------------------------------------------------------------- state ----
state_get() { [ -f "$STATE" ] && sed -n "s/^$1=//p" "$STATE" | tail -1; }
state_set() {
    touch "$STATE"; chmod 600 "$STATE"; own "$STATE"
    grep -v "^$1=" "$STATE" > "$STATE.tmp" 2>/dev/null || true
    echo "$1=$2" >> "$STATE.tmp"; mv "$STATE.tmp" "$STATE"
}

# --------------------------------------------------- reading old install ----
get_config_value() {   # NAME FILE
    sed -n "s/^[[:space:]]*define([[:space:]]*['\"]$1['\"][[:space:]]*,[[:space:]]*['\"]\(.*\)['\"][[:space:]]*);.*/\1/p" "$2" \
        | head -1 | sed "s/\\\\\(['\\\\]\)/\1/g"
}
tree_version() { sed -n "s/.*define('THIS_VERSION',[[:space:]]*'\([^']*\)'.*/\1/p" "$1/bootstrap.php" 2>/dev/null | head -1; }
fork_version() { [ -f "$1/include/fork-version.txt" ] && tr -d '[:space:]' < "$1/include/fork-version.txt"; }

find_installs() {
    local dirs=() d c
    for d in /var/www /srv /opt /usr/share/nginx /usr/local/www; do [ -d "$d" ] && dirs+=("$d"); done
    for d in $(grep -rhsiE '^[[:space:]]*(DocumentRoot|root)[[:space:]]+' /etc/apache2/sites-enabled /etc/httpd/conf.d /etc/nginx/sites-enabled /etc/nginx/conf.d 2>/dev/null \
            | sed -E 's/^[[:space:]]*(DocumentRoot|root)[[:space:]]+//I; s/[";]//g' | awk '{print $1}'); do
        [ -d "$d" ] && dirs+=("$d")
    done
    {
        for d in "${dirs[@]}"; do find "$d" -maxdepth 5 -path '*/include/ost-config.php' 2>/dev/null; done
    } | sed 's#/include/ost-config.php$##' | while read -r c; do
        c=$(cd "$c" 2>/dev/null && pwd) || continue
        echo "$c"
    done | sort -u
}

# --- database access to the OLD site (credentials from ost-config.php, in a 0600 file) ---
OLD_DEFAULTS=""
old_db_setup() {   # sets DB_NAME DB_PREFIX and OLD_DEFAULTS
    local cfg="$WEB_ROOT/include/ost-config.php" host user pass port=3306
    host=$(get_config_value DBHOST "$cfg"); DB_NAME=$(get_config_value DBNAME "$cfg")
    user=$(get_config_value DBUSER "$cfg"); pass=$(get_config_value DBPASS "$cfg")
    DB_PREFIX=$(get_config_value TABLE_PREFIX "$cfg"); DB_PREFIX=${DB_PREFIX:-ost_}
    [ -n "$host" ] && [ -n "$DB_NAME" ] && [ -n "$user" ] || return 1
    host=${host%%,*}
    if [[ "$host" == *:* ]]; then port=${host##*:}; host=${host%%:*}; fi
    OLD_DEFAULTS=$(mktemp); chmod 600 "$OLD_DEFAULTS"
    { echo "[client]"; echo "user=\"$user\""; echo "password=\"${pass//\\/\\\\}\""; echo "host=$host"; echo "port=$port"; } > "$OLD_DEFAULTS"
    MYSQL_BIN=$(command -v mysql || command -v mariadb || true)
    DUMP_BIN=$(command -v mysqldump || command -v mariadb-dump || true)
    [ -n "$MYSQL_BIN" ] && [ -n "$DUMP_BIN" ]
}
old_sql() { "$MYSQL_BIN" --defaults-extra-file="$OLD_DEFAULTS" -N -B "$DB_NAME" -e "$1" 2>/dev/null; }
trap '[ -n "$OLD_DEFAULTS" ] && rm -f "$OLD_DEFAULTS"' EXIT

# The old site keeps working, so the copy is compared with its row counts from just before and just after the dump.
COUNTED="ticket thread thread_entry user staff organization file attachment task config"
count_rows() {   # FILE: one "table rows" line per table
    local t; : > "$1"
    for t in $COUNTED; do echo "$t $(old_sql "SELECT COUNT(*) FROM ${DB_PREFIX}$t")" >> "$1"; done
}

dump_old_db() {   # DEST.gz
    local out="${1%.gz}" okd=1 extra
    count_rows "$1.before"
    for extra in "--no-tablespaces" ""; do
        if "$DUMP_BIN" --defaults-extra-file="$OLD_DEFAULTS" --single-transaction --routines --triggers $extra "$DB_NAME" > "$out" 2>"$out.err"; then okd=0; break; fi
    done
    if [ $okd -ne 0 ] || ! tail -c 300 "$out" | grep -q "Dump completed"; then
        bad "Database dump failed:"; sed 's/^/      /' "$out.err" | head -5; rm -f "$out" "$out.err"; return 1
    fi
    count_rows "$1.after"
    rm -f "$out.err"; gzip -f "$out"; chmod 600 "$1"
    gzip -t "$1" || { bad "The dump is not a valid gzip file"; return 1; }
    if zcat "$1" | grep -i 'utf8mb4_uca1400\|utf8mb3_uca1400' >/dev/null; then
        bad "The dump uses MariaDB-only collations (uca1400) that MySQL 8.4 cannot import."
        info "Convert the tables on the old server first, or ask for a MariaDB-based Docker setup."
        return 1
    fi
    ok "Database dumped: $1 ($(du -h "$1" | cut -f1))"
}

# ------------------------------------------------------------ Docker side ----
dc() { docker compose -p "$PROJECT" --project-directory "$REPO" --env-file "$ENV_FILE" -f "$REPO/docker-compose.yml" -f "$REPO/docker-compose.migrated.yml" "$@"; }
new_sql() {   # SQL → stdout (runs inside the new db container as the osTicket user)
    dc exec -T db sh -c 'mysql -u"$MYSQL_USER" -p"$MYSQL_PASSWORD" -N -B "$MYSQL_DATABASE" -e "$0"' "$1" 2>/dev/null
}
sql() { new_sql "$1"; }
# A shell in a throwaway container with one of the copy's volumes at /v (as root: the volume may be new or owned by others).
into() { local vol=$1; shift; docker run --rm -i --network none --user 0 -v "${PROJECT}_$vol:/v" --entrypoint sh "$IMAGE" -c "$1"; }
wait_db() {
    local i
    for i in $(seq 1 60); do
        dc exec -T db sh -c 'mysqladmin ping -h 127.0.0.1 -uroot -p"$MYSQL_ROOT_PASSWORD" --silent' >/dev/null 2>&1 && return 0
        sleep 2
    done
    return 1
}
port_free() { ! (ss -ltn 2>/dev/null || netstat -ltn 2>/dev/null) | awk '{print $4}' | grep -Eq "[:.]$1\$"; }
pick_port() {
    local p=${PORT:-8081}
    if [ -n "$PORT" ]; then port_free "$p" || die "Port $p is already in use."; echo "$p"; return; fi
    while ! port_free "$p"; do p=$((p + 1)); done
    echo "$p"
}

# ------------------------------------------------- installing Docker ----
docker_ready() { command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; }

# Install Docker Engine + Compose + Buildx from Docker's official repository (Debian/Ubuntu and RHEL families).
install_docker() {
    [ -r /etc/os-release ] || { bad "Cannot detect the operating system (/etc/os-release)."; return 1; }
    local ID="" ID_LIKE="" VERSION_CODENAME="" UBUNTU_CODENAME="" fam="" dist=""
    # shellcheck disable=SC1091
    . /etc/os-release
    case " $ID $ID_LIKE " in
        *" ubuntu "*) fam=apt; dist=ubuntu ;;
        *" debian "*) fam=apt; dist=debian ;;
        *" fedora "*) fam=rpm; dist=fedora ;;
        *" rhel "*|*" centos "*) fam=rpm; dist=centos; [ "$ID" = rhel ] && dist=rhel ;;
    esac
    [ -n "$fam" ] || { bad "Automatic Docker install supports Debian/Ubuntu and RHEL/Fedora families only (this is '$ID'). Install it from https://docs.docker.com/engine/install/"; return 1; }
    local pkgs="docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin"
    if [ "$fam" = apt ]; then
        local codename=${VERSION_CODENAME:-}
        [ "$dist" = ubuntu ] && [ -n "$UBUNTU_CODENAME" ] && codename=$UBUNTU_CODENAME
        [ -n "$codename" ] || { bad "Cannot detect the distribution codename."; return 1; }
        export DEBIAN_FRONTEND=noninteractive
        apt-get update -qq && apt-get install -y -qq ca-certificates curl >/dev/null || { bad "apt could not install ca-certificates/curl"; return 1; }
        install -m 0755 -d /etc/apt/keyrings
        curl -fsSL "https://download.docker.com/linux/$dist/gpg" -o /etc/apt/keyrings/docker.asc || { bad "Could not download Docker's signing key"; return 1; }
        chmod a+r /etc/apt/keyrings/docker.asc
        echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$dist $codename stable" > /etc/apt/sources.list.d/docker.list
        apt-get update -qq && apt-get install -y -qq $pkgs >/dev/null || { bad "apt could not install Docker"; return 1; }
    else
        local mgr; mgr=$(command -v dnf || command -v yum || true)
        [ -n "$mgr" ] || { bad "dnf/yum not found"; return 1; }
        cat > /etc/yum.repos.d/docker-ce.repo <<REPO
[docker-ce-stable]
name=Docker CE Stable
baseurl=https://download.docker.com/linux/$dist/\$releasever/\$basearch/stable
enabled=1
gpgcheck=1
gpgkey=https://download.docker.com/linux/$dist/gpg
REPO
        "$mgr" install -y -q $pkgs >/dev/null || { bad "$mgr could not install Docker"; return 1; }
    fi
    systemctl enable --now docker >/dev/null 2>&1 || service docker start >/dev/null 2>&1 || true
    local i; for i in 1 2 3 4 5 6 7 8 9 10; do docker info >/dev/null 2>&1 && break; sleep 2; done
    docker_ready || { bad "Docker was installed but is not working (check: systemctl status docker)"; return 1; }
    ok "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null) with Compose $(docker compose version --short 2>/dev/null) installed from Docker's official repository"
}

ensure_docker() {
    docker_ready && return 0
    head1 "Docker is missing or not working"
    echo "  This can install Docker Engine, Compose and Buildx from Docker's official package repository"
    echo "  (adds the repository and its signing key, installs packages, starts the docker service)."
    confirm "Install Docker now?" || { echo "Stopped. Install Docker yourself (https://docs.docker.com/engine/install/) and run this again."; exit 1; }
    install_docker || exit 1
}

# ----------------------------------------------------------------- checks ----
choose_web_root() {
    if [ -n "$WEB_ROOT" ]; then WEB_ROOT=$(cd "$WEB_ROOT" 2>/dev/null && pwd) || die "$WEB_ROOT does not exist"; return; fi
    local found; found=$(find_installs)
    local n; n=$(echo "$found" | grep -c . || true)
    if [ "$n" -eq 1 ]; then WEB_ROOT="$found"
    elif [ "$n" -eq 0 ]; then die "No osTicket install found. Pass its folder: $0 --check /var/www/osTicket/upload"
    else echo "More than one install found:"; echo "$found" | sed 's/^/  /'; die "Pass the one to move: $0 --check <folder>"; fi
}

# What the new backend does not take over from the PHP site as it is.
note_new_backend() {
    local f code languages=""
    for f in "$WEB_ROOT"/include/i18n/*.phar; do
        [ -s "$f" ] || continue; code=$(basename "$f" .phar)
        [ -d "$REPO/backend/locale/$code" ] || languages="$languages $code"
    done
    [ -n "$languages" ] && info "• Languages the new backend does not come with (they are converted):$languages"
    local plugins; plugins=$(old_sql "SELECT name FROM ${DB_PREFIX}plugin WHERE isactive=1 AND name NOT IN ('Oauth2 Client','LDAP Authentication and Lookup') AND name NOT LIKE '%ile%ystem%' AND name NOT LIKE '%on the filesystem%'" | tr '\n' ',')
    [ -n "$plugins" ] && warn "Active PHP plugins that do not run any more: ${plugins%,}. Install the new versions afterwards (backend/plugins/)."
    HELPDESK=$(old_sql "SELECT value FROM ${DB_PREFIX}config WHERE namespace='core' AND \`key\`='helpdesk_url'")
    local host; host=$(host_of "$HELPDESK")
    if [ -n "$host" ] && ! is_local_host "$host" && [[ "$HELPDESK" != https://* ]]; then
        warn "The help desk address is plain HTTP ($HELPDESK). The new sign-in needs HTTPS: --cutover will refuse until there is HTTPS in front."
    fi
    return 0
}

preflight() {
    head1 "1. The bare-metal install"
    local cfg="$WEB_ROOT/include/ost-config.php"
    info "Web root: $WEB_ROOT"
    [ -f "$cfg" ] && grep -q "OSTINSTALLED',TRUE" "$cfg" || { bad "$cfg missing or not an installed osTicket"; return; }
    OLD_FORK=$(fork_version "$WEB_ROOT"); OLD_CORE=$(tree_version "$WEB_ROOT")
    ok "osTicket ${OLD_CORE:-unknown}${OLD_FORK:+, fork $OLD_FORK}: the copy's database is upgraded if it needs it, the old one is not touched"
    [ -n "$(get_config_value SECRET_SALT "$cfg")" ] && ok "SECRET_SALT found (it will be kept)" || bad "SECRET_SALT missing in ost-config.php"

    head1 "2. Database"
    if ! old_db_setup; then
        bad "Cannot read the database settings, or the mysql / mysqldump client is missing (install the MySQL or MariaDB client)."; return
    fi
    if ! old_sql "SELECT 1" >/dev/null; then bad "Cannot connect to the old database with the settings in ost-config.php"; return; fi
    local ver size; ver=$(old_sql "SELECT VERSION()")
    size=$(old_sql "SELECT ROUND(SUM(data_length+index_length)/1024/1024) FROM information_schema.tables WHERE table_schema=DATABASE()")
    ok "Database $DB_NAME (prefix $DB_PREFIX), server $ver, about ${size:-?} MB"
    DB_MB=${size:-0}
    case "$ver" in *MariaDB*) warn "MariaDB source: the dump is imported into MySQL 8.4 (checked for incompatible collations at dump time)." ;; esac
    TICKETS=$(old_sql "SELECT COUNT(*) FROM ${DB_PREFIX}ticket")
    ok "${TICKETS:-?} tickets"

    head1 "3. Attachments and plugins"
    local bk; bk=$(old_sql "SELECT bk, COUNT(*) FROM ${DB_PREFIX}file GROUP BY bk" | tr '\t\n' ': ')
    info "File storage (backend:count): ${bk:-none}"
    ATTACH_SRC=""; FS_PLUGIN_PATH=""
    local row b c; while read -r b c; do
        [ -z "$b" ] && continue
        case "$b" in
            D) ok "$c file(s) stored in the database (copied with the dump)" ;;
            F) FS_PLUGIN_PATH=$(old_sql "SELECT value FROM ${DB_PREFIX}config WHERE namespace LIKE 'plugin.%' AND \`key\`='uploadpath' LIMIT 1")
               if [ -n "$FS_PLUGIN_PATH" ] && [ -d "$FS_PLUGIN_PATH" ]; then
                   ATTACH_SRC="$FS_PLUGIN_PATH"; ok "$c file(s) on disk in $FS_PLUGIN_PATH (copied; the plugin's path will be set to $CONTAINER_ATTACH in the copy)"
               else bad "$c file(s) are stored by the file-system plugin, but its folder ('$FS_PLUGIN_PATH') was not found."; fi ;;
            *) warn "$c file(s) are kept by the storage plugin '$b'. They stay where they are; install and set up the new version of that plugin in the copy (backend/plugins/storage-s3)." ;;
        esac
    done < <(old_sql "SELECT bk, COUNT(*) FROM ${DB_PREFIX}file GROUP BY bk" | tr '\t' ' ')
    [ -z "$ATTACH_SRC" ] && [ -d "$WEB_ROOT/attachments" ] && ATTACH_SRC="$WEB_ROOT/attachments"
    [ -n "$ATTACH_SRC" ] && info "Attachments folder to copy: $ATTACH_SRC ($(find "$ATTACH_SRC" -type f 2>/dev/null | wc -l | tr -d ' ') files, $(du -sh "$ATTACH_SRC" 2>/dev/null | cut -f1))"
    local plugs; plugs=$(old_sql "SELECT CONCAT(name, IF(isactive=1,' (active)',' (off)')) FROM ${DB_PREFIX}plugin" | tr '\n' ',')
    info "Plugins in the database: ${plugs:-none}"
    note_new_backend

    head1 "4. This machine"
    if ! command -v docker >/dev/null 2>&1; then
        bad "Docker is not installed. it can be installed for you (you are asked first), or see https://docs.docker.com/engine/install/"
    elif ! docker info >/dev/null 2>&1; then bad "The Docker daemon is not running or not reachable for root (you are asked first when running --check or --start)."
    elif ! docker compose version >/dev/null 2>&1; then bad "The Docker Compose v2 plugin is missing (you are asked first when running --check or --start)."
    else ok "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null), $(docker compose version --short 2>/dev/null)"; fi
    for c in openssl gzip tar curl; do command -v $c >/dev/null 2>&1 || bad "'$c' is required"; done
    local need=$(( (DB_MB + $(du -sm "$WEB_ROOT" 2>/dev/null | cut -f1) ) * 3 + 2048 ))
    local bdir=${BACKUP_DIR:-$HOME}; local free; free=$(df -Pm "$bdir" 2>/dev/null | awk 'NR==2{print $4}')
    if [ -n "$free" ] && [ "$free" -lt "$need" ]; then bad "Not enough free disk for the backup: ${free} MB free in $bdir, about ${need} MB needed."
    else ok "Disk space for the backup: ${free:-?} MB free (needs about ${need} MB)"; fi
    local droot; droot=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)
    if [ -n "$droot" ]; then free=$(df -Pm "$droot" 2>/dev/null | awk 'NR==2{print $4}')
        [ -n "$free" ] && [ "$free" -lt $((need)) ] && warn "Only ${free} MB free where Docker keeps its data ($droot)."; fi
    docker volume inspect "${PROJECT}_db_data" >/dev/null 2>&1 && [ -z "$(state_get STARTED)" ] && warn "Volumes of an earlier run exist (${PROJECT}_*); --cleanup removes them."

    head1 "5. Things this script does NOT move (you do these yourself)"
    list_outside_things
}

list_outside_things() {
    local f
    # web server / reverse proxy
    f=$(grep -rlsE "$(basename "$(dirname "$WEB_ROOT")")|osticket|osTicket" /etc/apache2/sites-enabled /etc/nginx/sites-enabled /etc/nginx/conf.d /etc/httpd/conf.d 2>/dev/null | head -5 | tr '\n' ' ')
    [ -n "$f" ] && info "• Web server / proxy configuration: $f  (it must point to the new port at cutover)"
    grep -rqsE "ProxyPass|proxy_pass" /etc/apache2/sites-enabled /etc/nginx/sites-enabled /etc/nginx/conf.d 2>/dev/null && info "• A reverse-proxy rule exists here (ProxyPass / proxy_pass): it is not changed."
    # Keycloak / SSO plugin
    local sso; sso=$(old_sql "SELECT name FROM ${DB_PREFIX}plugin WHERE name LIKE '%auth%' OR name LIKE '%Oauth%' OR name LIKE '%LDAP%'" | tr '\n' ',')
    [ -n "$sso" ] && info "• Sign-in plugins: ${sso%,}. The settings are in the database, but an identity provider (e.g. Keycloak) may need the new address as a redirect URI if it changes."
    # cron
    local cr; cr=$( { crontab -l 2>/dev/null; cat /etc/crontab /etc/cron.d/* 2>/dev/null; for u in www-data apache; do crontab -u $u -l 2>/dev/null; done; } | grep -E "cron\.php|api/pipe|osticket|osTicket|ost" | grep -v '^#' | head -5)
    if [ -n "$cr" ]; then info "• Cron entries for osTicket (remove them at the cutover; the Docker setup has its own background workers):"; echo "$cr" | sed 's/^/        /'; fi
    # mail piping
    grep -rqsE "api/pipe\.php|pipe\.php" /etc/aliases /etc/postfix /etc/exim4 2>/dev/null && info "• Mail piping to api/pipe.php is configured: it stops working. Set up IMAP or POP fetching under Admin Panel > Emails."
    # php.ini
    info "• Anything else on this machine that points at the old site (monitoring, backups, firewall, DNS, TLS certificates)."
    info "• The Docker copy neither sends nor fetches mail until the cutover. Only use it to look, do not work in it."
}

report() {
    echo ""
    if [ "$PROBLEMS" -gt 0 ]; then echo -e "${RED}${BOLD}Not ready: $PROBLEMS problem(s), $WARNINGS warning(s).${NC} Nothing was changed."; return 1; fi
    echo -e "${GREEN}${BOLD}Ready to move${NC} ($WARNINGS warning(s)). Nothing was changed. Next: $0 --start $WEB_ROOT"
}

# ------------------------------------------------------------------ build ----
# The script runs as root (sudo), but the update afterwards (./update.sh) may be run by the person who called sudo:
# give that person the generated files (they keep mode 600).
own() {
    [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ] || return 0
    chown "$SUDO_USER:$(id -gn "$SUDO_USER" 2>/dev/null || echo "$SUDO_USER")" "$@" 2>/dev/null || true
}

write_env() {   # PORT DBPASS ROOTPASS
    local tz; tz=$(cat /etc/timezone 2>/dev/null || timedatectl show -p Timezone --value 2>/dev/null || echo UTC)
    local url; url=$(old_sql "SELECT value FROM ${DB_PREFIX}config WHERE namespace='core' AND \`key\`='helpdesk_url'")
    {
        echo "# written by migrate-to-docker.sh: lets plain 'docker compose' and ./update.sh work in this folder"
        echo "COMPOSE_FILE=$COMPOSE_FILES"
        echo "COMPOSE_PROJECT_NAME=$PROJECT"
        echo "TZ=${tz:-UTC}"
        echo "WEB_BIND=127.0.0.1"
        echo "WEB_PORT=$1"
        echo "OST_DB_PREFIX=$DB_PREFIX"
        echo "MYSQL_ROOT_PASSWORD=$3"
        echo "MYSQL_DATABASE=$DB_NAME"
        echo "MYSQL_USER=osticket"
        echo "MYSQL_PASSWORD=$2"
        echo "BACKEND_SECRET_KEY=$(rand 50)"
        echo "BACKEND_ALLOWED_HOSTS=$(allowed_hosts "$url")"
        echo "BACKEND_AUTO_INSTALL=0"
        echo "# no mail is sent or fetched until the cutover"
        echo "BACKEND_MAIL_ENABLED=0"
    } > "$ENV_FILE"
    chmod 600 "$ENV_FILE"; own "$ENV_FILE"
}

build_images() {
    echo "  Building the images (this takes a few minutes the first time)..."
    dc build -q >/dev/null || { bad "Building the images failed (see the messages above)"; return 1; }
    ok "Images built from this repository"
}

import_db() {   # DUMP.gz
    dc exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "DROP DATABASE IF EXISTS \`$MYSQL_DATABASE\`; CREATE DATABASE \`$MYSQL_DATABASE\` CHARACTER SET utf8mb4; GRANT ALL ON \`$MYSQL_DATABASE\`.* TO \"$MYSQL_USER\"@\"%\";"' >/dev/null 2>&1 || { bad "Could not recreate the new database"; return 1; }
    # Views, triggers and routines are dumped with DEFINER=`olduser`@`host`; that user does not exist in the new database
    # (error 1449), so the definer is dropped and the objects belong to whoever imports them.
    if ! zcat "$1" | LC_ALL=C sed -E 's/DEFINER[[:space:]]*=[[:space:]]*(`[^`]*`|[^[:space:]`@]+)@(`[^`]*`|[^[:space:]`*]+)//g' | dc exec -T db sh -c 'mysql --max-allowed-packet=256M -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' 2>"$BACKUP_DIR/import.err"; then
        bad "Import into MySQL 8.4 failed:"; head -5 "$BACKUP_DIR/import.err" | sed 's/^/      /'; return 1
    fi
    ok "Database imported into the Docker copy"
}

write_config() {   # the old ost-config.php: the new backend reads SECRET_SALT from it
    into osticket_config 'cat > /v/ost-config.php && chmod 644 /v/ost-config.php' < "$WEB_ROOT/include/ost-config.php" \
        || { bad "Could not write ost-config.php into the Docker volume"; return 1; }
    ok "ost-config.php copied (same SECRET_SALT)"
}

copy_files() {   # attachments, uploaded images and language packs
    if [ -n "$ATTACH_SRC" ]; then
        tar -C "$ATTACH_SRC" -cf - . | into osticket_attachments 'find /v -mindepth 1 -delete; tar -xf - -C /v && chown -R 10001:10001 /v' \
            || { bad "Copying attachments failed"; return 1; }
        ok "Attachments copied"
    else info "No attachments folder to copy"; fi
    if [ -d "$WEB_ROOT/images" ]; then
        tar -C "$WEB_ROOT/images" -cf - . | into osticket_images 'tar -xf - -C /v && chown -R 10001:10001 /v && chmod -R a+rX /v' \
            || { bad "Copying the images failed"; return 1; }
        ok "Images copied"
    fi
    local f code packs; packs=$(mktemp -d)
    for f in "$WEB_ROOT"/include/i18n/*.phar; do
        [ -s "$f" ] || continue; code=$(basename "$f" .phar)
        [ -d "$REPO/backend/locale/$code" ] || cp "$f" "$packs/"
    done
    if [ -n "$(ls -A "$packs")" ]; then
        if docker run --rm --network none --user 0 -e DJANGO_SECRET_KEY=convert -v "$packs:/packs:ro" -v "$REPO/locale:/out" \
                --entrypoint python "$IMAGE" manage.py convert_language_packs /packs --out /out >/dev/null; then
            chmod -R a+rX "$REPO/locale"; ok "Language packs converted into $REPO/locale"
        else warn "Converting the language packs failed (backend/README.md, Languages)"; fi
    fi
    rm -rf "$packs"
}

# the old site's counts are compared before the copy is upgraded and used
verify_data() {   # DUMP.gz
    head1 "Verification: data (old site compared with the Docker copy)"
    local t a b n before=$PROBLEMS
    for t in $COUNTED; do
        a=$(awk -v t="$t" '$1==t{print $2}' "$1.before"); b=$(awk -v t="$t" '$1==t{print $2}' "$1.after")
        n=$(new_sql "SELECT COUNT(*) FROM ${DB_PREFIX}$t")
        if [ -z "$a" ] || [ -z "$b" ] || [ -z "$n" ]; then bad "$t: old ${a:-?}, new ${n:-?}"
        elif [ "$n" -ge "$((a < b ? a : b))" ] && [ "$n" -le "$((a > b ? a : b))" ]; then ok "$t: $n rows in both"
        else bad "$t: old $a, new $n"; fi
    done
    if [ -n "$ATTACH_SRC" ]; then
        o="$(find "$ATTACH_SRC" -type f | wc -l | tr -d ' ') files, $(find "$ATTACH_SRC" -type f -exec cat {} + 2>/dev/null | wc -c | tr -d ' ') bytes"
        n=$(into osticket_attachments 'echo "$(find /v -type f | wc -l | tr -d " ") files, $(find /v -type f -exec cat {} + 2>/dev/null | wc -c | tr -d " ") bytes"' </dev/null | tail -1)
        [ "$o" = "$n" ] && ok "attachments: $o in both" || bad "attachments: old $o, new ${n:-?}"
    fi
    [ "$PROBLEMS" -eq "$before" ]
}

upgrade_copy() {
    dc run --rm -T volumes-owner >/dev/null 2>&1 || { bad "Could not hand the upload folders to the backend"; return 1; }
    dc run --rm -T --no-deps backend python manage.py upgrade --yes || { bad "Upgrading the copy's database failed (see above)"; return 1; }
    if [ -n "$FS_PLUGIN_PATH" ]; then
        install_folder_storage || { bad "Could not install the storage plugin for the attachments on disk"; return 1; }
    fi
    ok "Database of the copy is ready for the new backend"
}

start_web() {
    readable_sources || { bad "Cannot make the code readable for the containers"; return 1; }
    dc up -d backend web >/dev/null 2>&1 || { bad "Could not start the containers"; return 1; }
    local i url="http://127.0.0.1:$(env_get WEB_PORT)"
    for i in $(seq 1 60); do curl -fs -o /dev/null "$url/api/v1/portal/session" && curl -fs -o /dev/null "$url/scp/app/client.html" && { ok "The Docker copy answers on $url"; return 0; }; sleep 2; done
    bad "The Docker copy did not answer at $url. See: cd $REPO && docker compose logs backend web"; return 1
}

# ----------------------------------------------------------- verification ----
verify_site() {
    head1 "Verification: the site"
    local port before=$PROBLEMS; port=$(env_get WEB_PORT)
    local hdr; hdr=$(curl -fsI "http://127.0.0.1:$port/scp/app/client.html" 2>/dev/null)
    [ -n "$hdr" ] && ok "the screens answer" || bad "the screens do not answer"
    echo "$hdr" | grep -qi 'x-content-type-options\|x-frame-options' && ok "security headers present" || warn "security headers not seen on the screens"
    if dc logs backend 2>&1 | grep -a 'Traceback (most recent call last)' >/dev/null; then bad "Errors in the backend log (docker compose logs backend)"; else ok "no errors in the backend log"; fi
    local pub; pub=$(docker ps --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Names}} {{.Ports}}' | grep -E '0\.0\.0\.0|:::' || true)
    [ -z "$pub" ] && ok "nothing is published on the network (127.0.0.1 only)" || bad "published beyond 127.0.0.1: $pub"
    [ "$PROBLEMS" -eq "$before" ]
}

# import, config and files, compare, upgrade, start, look at the site
load_copy() {   # DUMP.gz
    PROBLEMS=0
    import_db "$1" && write_config && copy_files || return 1
    verify_data "$1" || return 1
    upgrade_copy && start_web || return 1
    verify_site
}

# ---------------------------------------------------------------- modes ----
make_backup() {
    BACKUP_DIR=${BACKUP_DIR:-$HOME/osticket-migrate-$(date +%Y%m%d_%H%M%S)}
    mkdir -p "$BACKUP_DIR"; chmod 700 "$BACKUP_DIR"
    state_set BACKUP_DIR "$BACKUP_DIR"
    head1 "Backup → $BACKUP_DIR"
    dump_old_db "$BACKUP_DIR/database.sql.gz" || return 1
    tar -C "$(dirname "$WEB_ROOT")" -czf "$BACKUP_DIR/webroot.tar.gz" "$(basename "$WEB_ROOT")" 2>/dev/null || { bad "Could not archive the web root"; return 1; }
    tar -tzf "$BACKUP_DIR/webroot.tar.gz" >/dev/null 2>&1 || { bad "The web root archive is not readable"; return 1; }
    cp -p "$WEB_ROOT/include/ost-config.php" "$BACKUP_DIR/ost-config.php"; chmod 600 "$BACKUP_DIR/ost-config.php" "$BACKUP_DIR/webroot.tar.gz"
    ( cd "$BACKUP_DIR" && sha256sum database.sql.gz webroot.tar.gz ost-config.php > SHA256SUMS )
    ok "Web root archived: $BACKUP_DIR/webroot.tar.gz ($(du -h "$BACKUP_DIR/webroot.tar.gz" | cut -f1))"
}

do_start() {
    if [ -n "$(state_get STARTED)" ]; then
        [ -n "$(state_get VERIFIED_START)" ] && die "The Docker copy was already built and verified. Next step: $0 --final-sync (or --cleanup to begin again)."
        die "An earlier run did not finish. Run $0 --cleanup, then --start again (the backup it made is kept)."
    fi
    [ -z "$WEB_ROOT" ] && WEB_ROOT=$(state_get WEB_ROOT)
    choose_web_root
    [ ! -e "$ENV_FILE" ] || die "$ENV_FILE already exists (an earlier run, or an existing Docker setup in this folder). Move it away or run $0 --cleanup, then start again."
    ensure_docker
    preflight
    report || exit 1
    echo ""; confirm "Back up the old site and build the Docker copy next to it?" || { echo "Stopped. Nothing was changed."; exit 0; }
    state_set WEB_ROOT "$WEB_ROOT"; state_set ATTACH_SRC "$ATTACH_SRC"; state_set FS_PLUGIN_PATH "$FS_PLUGIN_PATH"; 
    PROBLEMS=0
    make_backup || exit 1
    local port; port=$(pick_port); state_set PORT "$port"
    head1 "Docker copy"
    write_env "$port" "$(rand 32)" "$(rand 32)"; ok "Credentials generated in $ENV_FILE (0600, not shown)"
    state_set STARTED 1
    build_images || exit 1
    dc up --no-start >/dev/null 2>&1 || { bad "Could not create the containers and volumes"; exit 1; }
    dc up -d db >/dev/null 2>&1 || { bad "Could not start the database container"; exit 1; }
    wait_db || { bad "The database container did not become ready"; exit 1; }
    if load_copy "$BACKUP_DIR/database.sql.gz"; then
        state_set VERIFIED_START 1
        echo ""; echo -e "${GREEN}${BOLD}The Docker copy matches the old site.${NC}"
        echo "  Look at it through an SSH tunnel:  ssh -L $port:127.0.0.1:$port <this-server>   then  http://127.0.0.1:$port/scp/"
        echo "  Do not work in it: data changed on the old site afterwards is brought over with --final-sync, which replaces the copy's. Mail is off there."
        echo "  Next: $0 --final-sync     (cutover checklist is printed at the end)"
    else
        echo -e "\n${RED}${BOLD}The copy does not match. Do not cut over.${NC} The old site was not touched. Fix the problem, or run $0 --cleanup and start again."
        exit 1
    fi
}

do_final() {
    [ -z "$(state_get CUTOVER)" ] || die "The Docker site is live (after --cutover). A final sync would overwrite its data with the old site's. Run --rollback first if you really want to go back."
    [ -n "$(state_get STARTED)" ] || die "Nothing to sync: run $0 --start first."
    WEB_ROOT=$(state_get WEB_ROOT); ATTACH_SRC=$(state_get ATTACH_SRC); FS_PLUGIN_PATH=$(state_get FS_PLUGIN_PATH)
    BACKUP_DIR=$(state_get BACKUP_DIR); local port; port=$(state_get PORT)
    old_db_setup || die "Cannot read the old database settings"
    local now; now=$(old_sql "SELECT value FROM ${DB_PREFIX}config WHERE namespace='core' AND \`key\`='isonline'")
    head1 "Final sync"
    echo "  This puts the OLD site offline for end users (isonline=0) so nothing new arrives, then copies the latest data."
    echo "  Before you continue:"
    echo "    • tell the agents to stop working in the old site"
    echo "    • stop the old site's mail fetching / cron for osTicket, or tickets fetched after the copy are lost at cutover"
    list_outside_things | grep -i "cron" -A3 | head -6
    echo ""
    [ "$ASSUME_YES" -eq 1 ] || { read -r -p "  Type FREEZE to continue: " a; [ "$a" = "FREEZE" ] || { echo "Stopped. Nothing was changed."; exit 0; }; }
    [ -n "$(state_get PREV_ISONLINE)" ] || state_set PREV_ISONLINE "${now:-1}"
    old_sql "UPDATE ${DB_PREFIX}config SET value='0' WHERE namespace='core' AND \`key\`='isonline'" >/dev/null
    ok "Old site is offline for end users (was ${now:-1}). Roll back with: $0 --unfreeze"
    local dump="$BACKUP_DIR/final-$(date +%Y%m%d_%H%M%S).sql.gz"
    dump_old_db "$dump" || exit 1
    dc stop web backend >/dev/null 2>&1
    wait_db || { bad "Docker database not ready"; exit 1; }
    build_images || exit 1
    if load_copy "$dump"; then
        state_set VERIFIED_FINAL 1
        print_checklist "$port"
    else
        echo -e "\n${RED}${BOLD}The copy does not match. Do not cut over.${NC} Roll back with: $0 --unfreeze"
        exit 1
    fi
}

print_checklist() {
    local port=$1
    local text; IFS= read -r -d "" text <<EOF

${BOLD}Cutover${NC}
 1. Check the copy once more:        ssh -L $port:127.0.0.1:$port <this-server>   then open http://127.0.0.1:$port/scp/  (log in, open a ticket and an attachment)
 2. Stop the OLD site's cron / mail fetching for osTicket (crontab entries listed above) if not already done.
 3. Switch over. The new sign-in needs HTTPS.
    - HTTPS is ended by a proxy on another machine:   sudo $0 --cutover
      It stops the old web server and lets the Docker site answer on the port the old site used.
    - HTTPS is ended by the web server on this machine: keep it, make it a reverse proxy to http://127.0.0.1:$port
      (pass the Host and X-Forwarded-For headers), then in $REPO:
        printf 'BACKEND_FORWARDED_PROTO=https\\\\nBACKEND_PROXY_HOPS=2\\\\nCOMPOSE_PROFILES=live\\\\n' >> .env
        sed -i '/^BACKEND_MAIL_ENABLED=/d' .env && docker compose up -d
 4. Remove the old cron.php jobs and mail piping. Mail is fetched over IMAP/POP by the mail container.
 5. From now on update it with:  cd $REPO && ./update.sh
 6. Keep the old install and the backups ($BACKUP_DIR) for at least a week.

${BOLD}Rollback (any time before you delete the old install)${NC}
 1. After --cutover:  sudo $0 --rollback     (old web server back on its port, Docker copy back on 127.0.0.1)
    Before --cutover:  point your proxy back at the old site if you changed it.
 2. $0 --unfreeze                    (puts the old site back online after a --final-sync)
 3. Re-enable the old cron / mail fetching if you stopped it.
 4. $0 --cleanup                     (removes the Docker copy; refuses while the Docker site is live)
 Data entered in the Docker copy after the cutover is not in the old site.
EOF
    echo -e "$text"
}


# ------------------------------------------------------------- cutover ----
svc() {   # svc ACTION UNIT   (systemd, else sysv service)
    if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then systemctl "$1" "$2" >/dev/null 2>&1
    else case "$1" in start|stop) service "$2" "$1" >/dev/null 2>&1 ;; *) return 0 ;; esac; fi
}
svc_enabled() { command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ] && systemctl is-enabled "$1" >/dev/null 2>&1; }
env_del() { grep -v "^$1=" "$ENV_FILE" > "$ENV_FILE.tmp"; cat "$ENV_FILE.tmp" > "$ENV_FILE"; rm -f "$ENV_FILE.tmp"; }
WORKERS="mail webhooks overdue housekeeping"

# Reads a curl -i answer for the staff login address: the old (classic) site returns the login page, which says "osTicket";
# version 3 and later redirects it to the React screens (/scp/app/).
# (grep without -q on purpose: with pipefail, -q stops reading at the first match, curl is killed mid-answer and the pipeline fails)
looks_like_site() { grep -i 'osticket\|^location: .*/scp/app/' >/dev/null; }

serves_site() {   # PORT → 0 when the site answers on that port (tried on 127.0.0.1 and on this machine's own addresses, since a virtual host can be bound to one address)
    local host addr; host=$(old_sql "SELECT value FROM ${DB_PREFIX}config WHERE namespace='core' AND \`key\`='helpdesk_url'" | sed -E 's#^[a-z]+://##; s#/.*##')
    for addr in 127.0.0.1 $(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | grep -v '^172\.\(1[6-9]\|2[0-9]\|3[01]\)\.'); do
        curl -si -m 8 -H "Host: ${host:-localhost}" "http://$addr:$1/scp/login.php" 2>/dev/null | looks_like_site && return 0
    done
    return 1
}

# Which web server answers for the old site, on which port and address?  Sets CUT_PORT CUT_BIND CUT_UNIT.
find_old_listener() {
    local line addr port bind proc cands="" n=0 own; own=$(grep '^WEB_PORT=' "$ENV_FILE" | cut -d= -f2)
    while read -r line; do
        addr=$(echo "$line" | awk '{print $4}'); port=${addr##*:}; bind=${addr%:*}
        proc=$(echo "$line" | sed -n 's/.*users:(("\([^"]*\)".*/\1/p')
        case "$proc" in apache2|httpd|nginx) ;; *) continue ;; esac
        [ "$port" = 443 ] || [ "$port" = "$own" ] && continue
        [ -n "$LISTEN_PORT" ] && [ "$port" != "$LISTEN_PORT" ] && continue
        case "$bind" in "*"|0.0.0.0|"[::]"|"::") bind=0.0.0.0 ;; esac
        echo "$cands" | grep -q "^$port " && continue
        if [ -n "$LISTEN_PORT" ] || serves_site "$port"; then cands="$cands$port $bind $proc"$'\n'; n=$((n + 1)); fi
    done < <(ss -ltnpH 2>/dev/null)
    cands=$(echo "$cands" | sed '/^$/d')
    if [ "$n" -eq 0 ]; then
        bad "No local web server (Apache/nginx) answering for the old site was found."
        info "If a proxy on ANOTHER machine or a custom setup is used, point it at this machine's new address yourself, or pass the old site's port with --listen-port N."
        return 1
    elif [ "$n" -gt 1 ]; then
        bad "More than one web server port answers for the site:"; echo "$cands" | sed 's/^/        port /'
        info "Pass the one to take over with --listen-port N."; return 1
    fi
    CUT_PORT=$(echo "$cands" | awk '{print $1}'); CUT_BIND=$(echo "$cands" | awk '{print $2}'); local pr; pr=$(echo "$cands" | awk '{print $3}')
    CUT_UNIT=$pr
}

wait_site() {   # PORT → 0 when the Docker site answers there
    local i; for i in $(seq 1 45); do serves_site "$1" && return 0; sleep 2; done; return 1
}

do_cutover() {
    [ -n "$(state_get VERIFIED_START)" ] || die "Run --start first (it builds and verifies the Docker copy)."
    [ -z "$(state_get CUTOVER)" ] || die "Already cut over. Use --rollback to go back."
    WEB_ROOT=$(state_get WEB_ROOT); old_db_setup || die "Cannot read the old database settings"
    head1 "Cutover: the Docker site takes over the old site's port"
    find_old_listener || exit 1
    local old_port; old_port=$(env_get WEB_PORT)
    local url host; url=$(old_sql "SELECT value FROM ${DB_PREFIX}config WHERE namespace='core' AND \`key\`='helpdesk_url'"); host=$(host_of "$url")
    # HTTPS terminated by this machine's web server would be lost
    if [ "$CUT_PORT" != 443 ] && serves_https_here; then
        bad "This machine's web server ends HTTPS (port 443) for the site: stopping it would take HTTPS away."
        info "Keep it and make it a reverse proxy to http://127.0.0.1:$old_port instead of --cutover (steps printed by --final-sync)."; exit 1
    fi
    if ! is_local_host "$host" && [[ "$url" != https://* ]]; then
        bad "The help desk address is plain HTTP ($url). Sign-in on the new stack works only over HTTPS, so nothing was switched."
        info "Put HTTPS in front (a reverse proxy with a certificate), set the address to https:// under Admin Panel > Settings > System"
        info "on the old site, run --final-sync again, then --cutover."; exit 1
    fi
    ok "The old site is served by '$CUT_UNIT' on ${CUT_BIND}:${CUT_PORT}"
    [ -n "$(state_get VERIFIED_FINAL)" ] || warn "No --final-sync was done: data changed on the old site since --start is NOT in the Docker copy."
    local others; others=$(ls /etc/apache2/sites-enabled /etc/nginx/sites-enabled /etc/nginx/conf.d /etc/httpd/conf.d 2>/dev/null | grep -v '^$\|:$' | grep -vi '^default\|^000-default\|^\.' | tr '\n' ' ')
    echo ""
    echo "  This will:"
    echo "    1. stop and disable '$CUT_UNIT' (it stops EVERY site it serves: ${others:-no other sites found})"
    echo "    2. start the Docker site on ${CUT_BIND}:${CUT_PORT} (the address the old site used; proxies and DNS stay as they are)"
    echo "    3. start the background workers and mail in the Docker copy"
    echo "  If the Docker site does not answer, step 1 is undone automatically. Undo later with: $0 --rollback"
    [ "$ASSUME_YES" -eq 1 ] || { read -r -p "  Type CUTOVER to continue: " a; [ "$a" = "CUTOVER" ] || { echo "Stopped. Nothing was changed."; exit 0; }; }

    local was_enabled=0; svc_enabled "$CUT_UNIT" && was_enabled=1
    state_set CUT_PORT "$CUT_PORT"; state_set CUT_BIND "$CUT_BIND"; state_set CUT_UNIT "$CUT_UNIT"; state_set CUT_WAS_ENABLED "$was_enabled"; state_set CUT_OLD_PORT "$old_port"
    cp -p "$ENV_FILE" "$ENV_FILE.pre-cutover"
    svc stop "$CUT_UNIT"; sleep 2
    if ss -ltnH 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]$CUT_PORT\$"; then
        bad "Port $CUT_PORT is still in use after stopping $CUT_UNIT (another process?). Restoring."; svc start "$CUT_UNIT"; exit 1
    fi
    env_set WEB_PORT "$CUT_PORT"; env_set WEB_BIND "$CUT_BIND"
    if ! is_local_host "$host"; then env_set BACKEND_FORWARDED_PROTO https; env_set BACKEND_PROXY_HOPS 2; fi
    if ! dc up -d backend web >/dev/null 2>&1 || ! wait_site "$CUT_PORT"; then
        bad "The Docker site does not answer on port $CUT_PORT. Undoing the cutover."
        dc stop web >/dev/null 2>&1; cp -p "$ENV_FILE.pre-cutover" "$ENV_FILE"; svc start "$CUT_UNIT"; dc up -d backend web >/dev/null 2>&1
        state_set CUT_PORT ""; exit 1
    fi
    [ "$was_enabled" -eq 1 ] && svc disable "$CUT_UNIT"
    # a --final-sync leaves the old site's "offline" flag in the copy: restore the setting the site had before
    local prev; prev=$(state_get PREV_ISONLINE)
    [ -n "$prev" ] && { new_sql "UPDATE ${DB_PREFIX}config SET value='$prev' WHERE namespace='core' AND \`key\`='isonline'" >/dev/null; ok "Site online/offline setting restored in the Docker copy (isonline=$prev)"; }
    env_set COMPOSE_PROFILES live; env_del BACKEND_MAIL_ENABLED
    dc up -d >/dev/null 2>&1 && ok "Background workers and mail are on in the Docker copy" || warn "The background workers did not start: cd $REPO && docker compose up -d"
    systemctl is-enabled docker >/dev/null 2>&1 || warn "The docker service is not enabled at boot: run 'systemctl enable docker' so the site comes back after a reboot."
    state_set CUTOVER 1
    ok "The Docker site now answers on ${CUT_BIND}:${CUT_PORT}"
    echo -e "$(cat <<MSG

${BOLD}Done. Check it now${NC}
  • open the public address, log in, open a ticket and an attachment
  • send a test reply and check that mail arrives; check that incoming mail creates a ticket
  • remove the cron.php jobs and mail piping of the old site (mail is fetched over IMAP/POP by the mail container)
  • update later with:  cd $REPO && ./update.sh
  • undo everything:   $0 --rollback   (data entered in the Docker site since now stays only there)
MSG
)"
    head1 "Also"
    switch_notes "$url" "$DB_PREFIX"
}

serves_https_here() {
    local host; host=$(old_sql "SELECT value FROM ${DB_PREFIX}config WHERE namespace='core' AND \`key\`='helpdesk_url'" | sed -E 's#^[a-z]+://##; s#/.*##')
    ss -ltnH 2>/dev/null | awk '{print $4}' | grep -Eq '[:.]443$' || return 1
    curl -ski -m 8 -H "Host: ${host:-localhost}" "https://127.0.0.1:443/scp/login.php" 2>/dev/null | looks_like_site
}

do_rollback() {
    [ -n "$(state_get CUTOVER)" ] || die "No cutover to undo."
    local unit port old; unit=$(state_get CUT_UNIT); port=$(state_get CUT_PORT); old=$(state_get CUT_OLD_PORT)
    echo "  This stops the Docker site, starts '$unit' again on port $port, and turns the Docker copy's workers and mail off."
    echo "  Data entered in the Docker site since the cutover stays only in the Docker copy (it is not copied back)."
    [ "$ASSUME_YES" -eq 1 ] || { read -r -p "  Type ROLLBACK to continue: " a; [ "$a" = "ROLLBACK" ] || { echo "Stopped."; exit 0; }; }
    dc stop web backend $WORKERS >/dev/null 2>&1
    env_set WEB_PORT "$old"; env_set WEB_BIND 127.0.0.1; env_set BACKEND_MAIL_ENABLED 0
    env_del COMPOSE_PROFILES; env_del BACKEND_FORWARDED_PROTO; env_del BACKEND_PROXY_HOPS
    svc start "$unit"; [ "$(state_get CUT_WAS_ENABLED)" = 1 ] && svc enable "$unit"
    dc up -d backend web >/dev/null 2>&1
    state_set CUTOVER ""
    WEB_ROOT=$(state_get WEB_ROOT); old_db_setup >/dev/null 2>&1 && serves_site "$port" && ok "The old site answers on port $port again" || warn "Check that $unit is running and the old site answers on port $port."
    [ -z "$(state_get PREV_ISONLINE)" ] || warn "The old site is still offline for end users (from --final-sync). Put it back online: $0 --unfreeze"
    ok "The Docker copy is back on 127.0.0.1:$old with mail off. Remove it with $0 --cleanup if you no longer need it."
}

do_unfreeze() {
    [ -n "$(state_get PREV_ISONLINE)" ] || die "The old site was not frozen by this script."
    WEB_ROOT=$(state_get WEB_ROOT); old_db_setup || die "Cannot read the old database settings"
    old_sql "UPDATE ${DB_PREFIX}config SET value='$(state_get PREV_ISONLINE)' WHERE namespace='core' AND \`key\`='isonline'" >/dev/null
    ok "Old site restored to isonline=$(state_get PREV_ISONLINE)"
    state_set PREV_ISONLINE ""
}

do_cleanup() {
    [ -z "$(state_get CUTOVER)" ] || die "The Docker site is live (after --cutover). --cleanup would delete its database. Run $0 --rollback first (data entered since the cutover would stay only in the Docker copy that --cleanup then deletes)."
    echo "This removes the Docker copy this script created (containers, volumes, images, generated files)."
    echo "It never touches the backups or the old install."
    confirm "Remove the Docker copy?" || exit 0
    if [ -f "$ENV_FILE" ]; then COMPOSE_PROFILES=live dc down -v --remove-orphans >/dev/null 2>&1 && ok "Containers and volumes removed"; fi
    docker rmi "$IMAGE" osticket-migrated-web >/dev/null 2>&1 || true
    rm -f "$ENV_FILE" "$ENV_FILE.pre-cutover"
    [ -n "$(state_get PREV_ISONLINE)" ] && warn "The old site is still frozen: run $0 --unfreeze"
    local b; b=$(state_get BACKUP_DIR); rm -f "$STATE"
    ok "Done."; [ -n "$b" ] && info "Backups kept in $b"
}

case "$MODE" in
    check)    choose_web_root; ensure_docker; preflight; report; exit $? ;;
    start)    do_start ;;
    final)    do_final ;;
    cutover)  do_cutover ;;
    rollback) do_rollback ;;
    unfreeze) do_unfreeze ;;
    cleanup)  do_cleanup ;;
esac
