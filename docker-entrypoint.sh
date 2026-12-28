#!/bin/bash
set -e

# 1. Start background services
# OST_DISABLE_CRON=1 keeps the cron daemon off (used by migrate-to-docker.sh until the cutover)
if [ "${OST_DISABLE_CRON:-0}" != "1" ]; then
    service cron start
else
    echo "Cron daemon not started (OST_DISABLE_CRON=1)"
fi

# images/ is a volume (Asset Manager uploads): bring in this image's own files, also after an upgrade
if [ -d /opt/osticket-images ]; then
    cp -a /opt/osticket-images/. /var/www/html/images/
fi

# 2. Wait for MySQL (Ensures the DB is ready before we attempt installation)
echo "Waiting for MySQL (db:3306) to become available..."
while ! timeout 1s bash -c "echo > /dev/tcp/db/3306" 2>/dev/null; do
    sleep 2
done
echo "MySQL is up!"

# True when the database already holds an osTicket install for this prefix.
# That happens when upgrading from the old layout (code bind-mounted, config
# in ./osTicket/upload/include) because the config now lives in a volume.
database_has_install() {
    php -r '
        mysqli_report(MYSQLI_REPORT_OFF);
        $m = @new mysqli(getenv("OST_DB_HOST") ?: "db", getenv("OST_DB_USER") ?: "osticket",
            getenv("OST_DB_PASS") ?: "password", getenv("OST_DB_NAME") ?: "osticket");
        if ($m->connect_errno) exit(2);
        $p = str_replace(["_", "%"], ["\\_", "\\%"], $m->real_escape_string(getenv("OST_DB_PREFIX") ?: "ost_"));
        $r = $m->query("SHOW TABLES LIKE \"{$p}config\"");
        exit($r && $r->num_rows ? 0 : 1);
    '
}

# Applies the .env settings about addresses, then becomes Apache
start_apache() {
    local options=()
    php /usr/local/lib/osticket/set-trusted-proxies.php "$CONFIG_FILE"
    export OST_APACHE_PROXIES="" OST_APACHE_STAFF=""
    if [ -n "${OST_TRUSTED_PROXIES:-}" ] \
            && OST_APACHE_PROXIES=$(php /usr/local/lib/osticket/check-addresses.php OST_TRUSTED_PROXIES 2>/dev/null); then
        options+=(-DOstProxy)
    fi
    if [ -n "${OST_STAFF_ALLOWED_IPS:-}" ]; then
        if OST_APACHE_STAFF=$(php /usr/local/lib/osticket/check-addresses.php OST_STAFF_ALLOWED_IPS); then
            options+=(-DOstStaff)
            echo "Staff pages (/scp) only from: $OST_APACHE_STAFF"
        else
            options+=(-DOstStaffClosed)
            echo "Staff pages (/scp) are closed to everyone until STAFF_ALLOWED_IPS is corrected in .env"
        fi
    fi
    unset OST_PASSWD OST_DB_PASS
    echo "Starting Apache..."
    exec apache2-foreground "${options[@]}"
}

# 3. Prepare for Installation
CONFIG_FILE="/var/www/html/include/ost-config.php"
SAMPLE_FILE="/var/www/html/include/ost-sampleconfig.php"

if [ ! -f "$CONFIG_FILE" ] || ! grep -q "define('OSTINSTALLED',TRUE);" "$CONFIG_FILE"; then
    if database_has_install; then
        cat <<'MSG'
============================================================================
osTicket database found, but there is no ost-config.php in the config volume.

This looks like an upgrade from the old Docker layout (code bind-mounted from
./osTicket/upload, config stored in ./osTicket/upload/include/ost-config.php).
Automatic installation is skipped so your data is not touched.

Copy your existing config into the volume once, then restart:

  docker compose run --rm -T --no-deps --entrypoint sh web -c \
    'cat > /var/osticket-config/ost-config.php && chown www-data:www-data /var/osticket-config/ost-config.php' \
    < osTicket/upload/include/ost-config.php
  docker compose restart web

If the site then shows "offline", sign in at /scp/ as an administrator to run the
database upgrader (back up the database first). See README.md.
============================================================================
MSG
        # Stay up (instead of a restart loop) so the message is easy to find
        exec tail -f /dev/null
    fi

    if [ -z "${OST_PASSWD:-}" ] || [ -z "${OST_DB_PASS:-}" ]; then
        echo "osTicket is not installed: set OST_PASSWD (admin password) and OST_DB_PASS in .env, then run: docker compose up -d"
        exec tail -f /dev/null
    fi

    for name in OST_PASSWD OST_DB_PASS; do
        case "${!name}" in
            password|'superadmin!')
                echo "osTicket is not installed: $name in .env is a well known default. Set your own, then run: docker compose up -d"
                exec tail -f /dev/null ;;
        esac
    done

    echo "osTicket not installed. Preparing for automatic installation..."
    [ -f /var/www/html/setup/install.php ] || cp -a /opt/osticket-setup/. /var/www/html/setup/
    
    # Create writable config file from sample
    # cat (not cp) so it writes through the config symlink baked into the image
    cat "$SAMPLE_FILE" > "$CONFIG_FILE"
    chmod 0666 "$CONFIG_FILE"
    
    # 4. The installer runs on a temporary server that only this container can reach: Apache, which
    # listens on the published port, starts after the installation
    runuser -u www-data -- env -u OST_PASSWD -u OST_DB_PASS \
        php -S 127.0.0.1:8000 -t /var/www/html > /tmp/installer-server.log 2>&1 &
    INSTALLER_PID=$!
    for i in {1..30}; do
        timeout 1s bash -c "echo > /dev/tcp/127.0.0.1/8000" 2>/dev/null && break
        sleep 1
    done
    
    # 5. Automatically submit the installer form using URL-encoding for safety
    echo "Submitting installation form..."
    
    curl -s -X POST http://127.0.0.1:8000/setup/install.php \
        --data-urlencode "s=install" \
        --data-urlencode "name=${OST_NAME:-osTicket Support}" \
        --data-urlencode "helpdesk_url=${OST_HELPDESK_URL:-http://localhost:${WEB_PORT:-8080}/}" \
        --data-urlencode "email=${OST_EMAIL:-support@example.com}" \
        --data-urlencode "fname=${OST_FNAME:-Admin}" \
        --data-urlencode "lname=${OST_LNAME:-User}" \
        --data-urlencode "admin_email=${OST_ADMIN_EMAIL:-admin@example.com}" \
        --data-urlencode "username=${OST_USERNAME:-admin}" \
        --data-urlencode "passwd=${OST_PASSWD}" \
        --data-urlencode "passwd2=${OST_PASSWD}" \
        --data-urlencode "prefix=${OST_DB_PREFIX:-ost_}" \
        --data-urlencode "dbhost=${OST_DB_HOST:-db}" \
        --data-urlencode "dbname=${OST_DB_NAME:-osticket}" \
        --data-urlencode "dbuser=${OST_DB_USER:-osticket}" \
        --data-urlencode "dbpass=${OST_DB_PASS}" \
        --data-urlencode "timezone=${OST_TIMEZONE:-UTC}" \
        --data-urlencode "lang_id=1" > /tmp/install_response.txt 2>&1
    
    # 6. Wait for installation to finish writing to the config file
    echo "Waiting for installation to finalize..."
    SUCCESS=0
    for i in {1..30}; do
        if grep -q "define('OSTINSTALLED',TRUE);" "$CONFIG_FILE" 2>/dev/null; then
            echo "Installation completed successfully!"
            SUCCESS=1
            break
        fi
        sleep 2
    done
    
    kill "$INSTALLER_PID" 2>/dev/null || true
    wait "$INSTALLER_PID" 2>/dev/null || true

    if [ $SUCCESS -ne 1 ]; then
        chmod 0644 "$CONFIG_FILE"
        echo "Installation failed, so the web server was not started. See /tmp/install_response.txt in the container,"
        echo "fix .env, then run: docker compose up -d --force-recreate web"
        exec tail -f /dev/null
    fi

    # Remove the installer; a bind-mounted setup/ (docker-compose.dev.yml) is left alone
    if mountpoint -q /var/www/html/setup; then
        find /var/www/html/setup -mindepth 1 -delete
        echo "Setup directory secured."
    fi

    # Lock down config file and ownership post-install
    chmod 0644 "$CONFIG_FILE"
    chown -R www-data:www-data /var/www/html/attachments /var/www/html/images
    
    start_apache
else
    echo "osTicket already installed."
    chown -R www-data:www-data /var/www/html/attachments /var/www/html/images
    start_apache
fi