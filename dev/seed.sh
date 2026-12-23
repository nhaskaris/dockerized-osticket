#!/usr/bin/env bash
# Writes backend/api/install/seed.sql, what `manage.py install` loads: the tables and starting data of a fresh osTicket,
# taken from PHP's own installer running against a throwaway database. Run it again when the schema changes.
#   dev/seed.sh <web image built from this checkout>
set -euo pipefail
image="${1:-dockerized-osticket-web:latest}"
root="$(cd "$(dirname "$0")/.." && pwd)"
net="ost-seed-$$"
pass="$(openssl rand -hex 16)"

cleanup() { docker rm -f "$net-db" "$net-web" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker network create "$net" >/dev/null
docker run -d --name "$net-db" --network "$net" --network-alias db -e MYSQL_ROOT_PASSWORD="$pass" \
    -e MYSQL_DATABASE=osticket -e MYSQL_USER=osticket -e MYSQL_PASSWORD="$pass" mysql:8.4 >/dev/null
until docker exec -e MYSQL_PWD="$pass" "$net-db" mysql -h127.0.0.1 -uosticket -e 'SELECT 1' osticket >/dev/null 2>&1; do sleep 2; done

docker run -d --name "$net-web" --network "$net" -e OST_DB_HOST=db -e OST_DB_NAME=osticket -e OST_DB_USER=osticket \
    -e OST_DB_PASS="$pass" -e OST_PASSWD="Aa1-$pass" -e OST_USERNAME=seedadmin -e OST_NAME="osTicket Support" \
    -e OST_EMAIL=support@example.com -e OST_ADMIN_EMAIL=admin@example.com -e OST_HELPDESK_URL=http://localhost/ \
    -e OST_TIMEZONE=UTC -e OST_DISABLE_CRON=1 "$image" >/dev/null
for _ in $(seq 60); do
    docker logs "$net-web" 2>&1 | grep -q "Installation completed successfully" && break
    sleep 2
done
docker logs "$net-web" 2>&1 | grep -q "Installation completed successfully" || { docker logs "$net-web"; exit 1; }
sleep 3

mkdir -p "$root/backend/api/install"
docker exec -e MYSQL_PWD="$pass" "$net-db" mysqldump -uroot --skip-comments --compact --hex-blob --no-tablespaces \
    --skip-set-charset --default-character-set=utf8mb4 --ignore-table=osticket.ost_session \
    --ignore-table=osticket.ost_syslog osticket > "$root/backend/api/install/seed.sql"
docker exec -e MYSQL_PWD="$pass" "$net-db" mysqldump -uroot --skip-comments --compact --no-data --no-tablespaces \
    --skip-set-charset osticket ost_session ost_syslog >> "$root/backend/api/install/seed.sql"

python3 -I "$root/dev/seed_clean.py" "$root/backend/api/install/seed.sql"
