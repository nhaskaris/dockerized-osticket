#!/bin/bash
# Runs before MySQL's own start script: a NEW database is not created with an empty or well known password.
# A database that already exists is never checked.
if [ ! -d /var/lib/mysql/mysql ]; then
    for name in MYSQL_ROOT_PASSWORD MYSQL_PASSWORD; do
        case "${!name}" in
            ''|password|'superadmin!')
                echo "ERROR: $name in .env is empty or a well known default. Set your own, then: docker compose up -d" >&2
                exit 1 ;;
        esac
    done
fi
exec docker-entrypoint.sh "$@"
