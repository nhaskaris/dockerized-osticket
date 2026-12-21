#!/bin/bash
# Gives the backend's database user every right it needs (the list is backend/api/grants.py) and then checks the result.
# Safe to run again; run it after every update of the backend, because new features can need new rights.
#
#   backend/tools/apply-grants.sh                 # the user is created once, see backend/README.md
#   GRANT_HOST=10.0.0.% backend/tools/apply-grants.sh   # when the database user was created for another host than %
#
# It uses the root password of the database container (MYSQL_ROOT_PASSWORD) and never prints it.
set -euo pipefail
cd "$(dirname "$0")/../.."

dc() { docker compose -f docker-compose.yml -f docker-compose.backend.yml "$@"; }

echo "Applying the grants of the backend to the database user..."
dc exec -T backend python manage.py check_grants --sql --host "${GRANT_HOST:-%}" \
    | dc exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"'
dc exec -T backend python manage.py check_grants
