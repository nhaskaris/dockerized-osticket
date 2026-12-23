#!/bin/bash
set -e

# 1. Start background services
# OST_DISABLE_CRON=1 keeps the cron daemon off (used by migrate-to-docker.sh until the cutover)
if [ "${OST_DISABLE_CRON:-0}" != "1" ]; then
    service cron start
else
    echo "Cron daemon not started (OST_DISABLE_CRON=1)"
fi

# 1b. Send /api/v1/ to the Django backend when OST_BACKEND_URL is set (docker-compose.backend.yml); every other
# address stays with PHP. Without it nothing is proxied and the Apache setup is the one of the plain image.
BACKEND_CONF=zz-osticket-backend
if [ -n "${OST_BACKEND_URL:-}" ]; then
    if printf '%s' "$OST_BACKEND_URL" | grep -Eq '^https?://[A-Za-z0-9._-]+(:[0-9]{1,5})?$'; then
        case "${OST_BACKEND_FORWARDED_PROTO:-}" in
            "")    PROTO_LINE='RequestHeader set X-Forwarded-Proto "expr=%{REQUEST_SCHEME}"' ;;
            http|https) PROTO_LINE="RequestHeader set X-Forwarded-Proto \"$OST_BACKEND_FORWARDED_PROTO\"" ;;
            *) echo "OST_BACKEND_FORWARDED_PROTO must be http or https"; exit 1 ;;
        esac
        cat > /etc/apache2/conf-available/$BACKEND_CONF.conf <<CONF
# Written by docker-entrypoint.sh from OST_BACKEND_URL. Do not edit: it is rewritten at every start.
ProxyRequests Off
ProxyPreserveHost On
# a client-sent Proxy header must never reach the backend (httpoxy)
RequestHeader unset Proxy early
# never believe a forwarded protocol from the outside; the next line says what this server knows
RequestHeader unset X-Forwarded-Proto
$PROTO_LINE
ProxyPass        /api/v1/ $OST_BACKEND_URL/api/v1/ timeout=60
ProxyPassReverse /api/v1/ $OST_BACKEND_URL/api/v1/
CONF
        # OST_BACKEND_PAGES=1: the addresses of the PHP pages (bookmarks, links in mails) are answered by the backend too
        if [ "${OST_BACKEND_PAGES:-0}" = "1" ]; then
            cat >> /etc/apache2/conf-available/$BACKEND_CONF.conf <<CONF
ProxyPassMatch "^/(api/(?:http\.php/)?(?:tickets\.json|tickets/.+|(?:lists|filters)(?:[./].*)?|tasks/cron))\$"  "$OST_BACKEND_URL/\$1"
ProxyPassMatch "^(/)\$"  "$OST_BACKEND_URL\$1"
ProxyPassMatch "^/((?:index|open|tickets|view|login|logout|account|profile|pwreset|email-change|status|offline|logo|avatar)\.php)\$"  "$OST_BACKEND_URL/\$1"
ProxyPassMatch "^/(kb/(?:index\.php|faq\.php)?|pages/[^.]*|pages/index\.php/[^.]*)\$"  "$OST_BACKEND_URL/\$1"
ProxyPassMatch "^/(scp/(?:(?:index|login|pwreset|tickets|tasks|users|orgs|kb|faq|profile|logo|admin|apikeys|audits|banlist|canned|categories|dashboard|departments|directory|emails|emailsettings|filters|forms|helptopics|issues|lists|logs|pages|plugins|queues|roles|schedules|settings|slas|staff|system|teams|templates)\.php)?)\$"  "$OST_BACKEND_URL/\$1"
CONF
        fi
        a2enconf $BACKEND_CONF >/dev/null
        echo "Proxying /api/v1/ to $OST_BACKEND_URL"
    else
        echo "OST_BACKEND_URL must look like http://backend:8000 (no path, no spaces); the backend is NOT proxied."
        a2disconf $BACKEND_CONF >/dev/null 2>&1 || true
    fi
else
    a2disconf $BACKEND_CONF >/dev/null 2>&1 || true
fi

# images/ is a volume (Asset Manager uploads): bring in this image's own files, also after an upgrade
if [ -d /opt/osticket-images ]; then
    cp -a /opt/osticket-images/. /var/www/html/images/
fi

# With the backend that volume is shared (/assets there): let its group (10001) write. Called after every chown of the
# site to www-data.
share_images() {
    [ -n "${OST_BACKEND_URL:-}" ] || return 0
    chgrp 10001 /var/www/html/images && chmod 2775 /var/www/html/images
}

# the backend serves the portal page under the old addresses, so it needs the built file of this image
if [ -d /opt/osticket-app ] && [ -f /var/www/html/scp/app/client.html ]; then
    cp /var/www/html/scp/app/client.html /opt/osticket-app/
    chmod 0644 /opt/osticket-app/client.html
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

    echo "osTicket not installed. Preparing for automatic installation..."
    
    # Create writable config file from sample
    # cat (not cp) so it writes through the config symlink baked into the image
    cat "$SAMPLE_FILE" > "$CONFIG_FILE"
    chmod 0666 "$CONFIG_FILE"
    
    # 4. Start Apache in background to handle the install request
    apache2-foreground &
    APACHE_PID=$!
    
    # Wait for Apache to be ready to accept the curl request
    sleep 5
    
    # 5. Automatically submit the installer form using URL-encoding for safety
    echo "Submitting installation form..."
    
    curl -s -X POST http://localhost/setup/install.php \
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
    
    if [ $SUCCESS -eq 1 ]; then
        # Rename setup directory for security
        if [ -d "/var/www/html/setup" ]; then
            mv /var/www/html/setup /var/www/html/setup_disabled_$(date +%s)
            echo "Setup directory secured."
        fi

        # Lock down config file and ownership post-install
        chmod 0644 "$CONFIG_FILE"
        chown -R www-data:www-data /var/www/html
        share_images
    else
        echo "Installation timed out or failed. Check /tmp/install_response.txt"
    fi
    
    # Apache is already running in the background, we must wait on it
    wait $APACHE_PID
else
    echo "osTicket already installed."
    # every new container gets setup/ back from the image; a bind-mounted tree (docker-compose.dev.yml) is left alone
    if ! mountpoint -q /var/www/html; then
        rm -rf /var/www/html/setup /var/www/html/setup_disabled_*
    fi
    chown -R www-data:www-data /var/www/html
    share_images
    echo "Starting Apache..."
    exec apache2-foreground
fi